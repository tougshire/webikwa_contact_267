import logging
from datetime import timedelta

from django.conf import settings
from django.core.mail import EmailMessage
from django.db import models
from django.http import HttpResponseNotAllowed
from django.shortcuts import redirect
from django.utils import timezone
from django.utils.cache import add_never_cache_headers
from django.urls import reverse
from wagtail.admin.panels import FieldPanel
from wagtail.contrib.routable_page.models import RoutablePageMixin, path
from wagtailmarkdown.fields import MarkdownField
from wagtail.models import Page

from .forms import ContactForm
from .utils import client_ip, hash_ip, get_setting, turnstile_enabled, verify_turnstile

logger = logging.getLogger(__name__)

DEFAULT_CONSENT = "I agree that my details may be stored and used to reply to me."

class ContactMessage(models.Model):
    """A submitted contact form message.

    Privacy notes:
      * Only the data needed to reply is stored.
      * The sender's IP is never stored in clear text, only an HMAC hash
        (used for rate limiting and abuse correlation).
      * Deliberately NOT added to Wagtail's search index, so no second copy
        of the personal data is made.
      * Messages are purged after CONTACT_RETENTION_DAYS by the
        `purge_contact_messages` management command.
    """

    name = models.CharField(max_length=100)
    email = models.EmailField()
    subject = models.CharField(max_length=150, blank=True)
    message = models.TextField()
    consent = models.BooleanField(default=False)
    ip_hash = models.CharField(max_length=64, blank=True, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    handled = models.BooleanField(default=False)
    page = models.ForeignKey(
        "wagtailcore.Page",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
        help_text="The contact page this message was sent from",
    )

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"#{self.pk} from {self.name} ({self.created_at:%Y-%m-%d})"


class ContactPage(RoutablePageMixin, Page):
    """A spam-protected contact form that lives in the Wagtail page tree."""

    template = "webikwa_264/contact_page.html"
    thanks_template = "webikwa_264/contact_thanks.html"
    subpage_types = []

    intro = MarkdownField(
        blank=True,
        help_text="Shown above the form, e.g. what the form is for.",
    )
    consent_text = models.CharField(
        max_length=255,
        default=DEFAULT_CONSENT,
        help_text="Label for the required consent checkbox.",
    )
    privacy_page = models.ForeignKey(
        "wagtailcore.Page",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
        help_text="Optional: your privacy notice. A link is shown beside the consent box.",
    )
    thank_you_text = MarkdownField(
        blank=True, help_text="Shown after the form is submitted."
    )
    notify_email = models.EmailField(
        blank=True,
        help_text="Where to send a notification. Leave blank to use WEBIKWA_CONTACT['notify_email'] from settings.",
    )

    content_panels = Page.content_panels + [
        FieldPanel("intro"),
        FieldPanel("consent_text"),
        FieldPanel("privacy_page"),
        FieldPanel("thank_you_text"),
        FieldPanel("notify_email"),
    ]

    def get_context(self, request, *args, **kwargs):
        context = super().get_context(request, *args, **kwargs)
        try:  # Webikwa's sidebars; harmless if the app isn't present
            from webikwa_264.models import get_sidebars

            context["sidebars"] = get_sidebars(request)
        except ImportError:
            pass
        context["turnstile_site_key"] = (
            settings.TURNSTILE_SITE_KEY if turnstile_enabled() else ""
        )
        return context

    def _respond(self, request, template, status=200, **extra):
        response = self.render(
            request, template=template, context_overrides=extra
        )
        response.status_code = status
        add_never_cache_headers(response)
        return response

    # -- helpers -----------------------------------------------------------------
    @staticmethod
    def _rate_limited(ip_hash):
        now = timezone.now()
        recent_messages_per_ip = ContactMessage.objects.filter(
            ip_hash=ip_hash, created_at__gte=now - timedelta(hours=.5)
        ).count()
        if recent_messages_per_ip >= get_setting("max_per_ip_per_halfhour"):
            return True
        daily_messages_total = ContactMessage.objects.filter(
            created_at__gte=now - timedelta(days=1)
        ).count()
        return daily_messages_total >= get_setting("max_total_per_day")

    def _notify(self, msg):
        admin_base = getattr(settings, "WAGTAILADMIN_BASE_URL", "").rstrip("/")
        admin_link = admin_base + reverse(
            "wagtailsnippets_webikwa_contact_267_contactmessage:edit", args=[msg.pk]
        )

        to = self.notify_email or get_setting("notify_email")
        if not to:
            return
        body = f"New contact message #{msg.subject} received at {msg.created_at:%Y-%m-%d %H:%M} UTC.\n"
        if get_setting("email_include_body"):
            body += f"\nFrom: {msg.name} <{msg.email}>\nSubject: {msg.subject}\n\n{msg.message}\n"
        else:
            body += f"\nLog in to the Wagtail admin panel (Contact messages) {admin_link} to read it."
        try:
            # Fixed subject; visitor input only appears as a validated Reply-To.
            EmailMessage(
                subject=f"New contact message: {msg.subject}",
                body=body,
                to=[to],
                reply_to=[msg.email],
            ).send(fail_silently=False)
        except Exception:
            # Already safely stored; don't lose the message over SMTP trouble.
            logger.exception("Contact notification email failed for #%s", msg.pk)

    # -- routes ------------------------------------------------------------------
    @path("")
    def form_view(self, request):
        if request.method not in ("GET", "HEAD", "POST"):
            return HttpResponseNotAllowed(["GET", "POST"])

        ip = client_ip(request)
        ip_hash = hash_ip(ip)
        label = self.consent_text or DEFAULT_CONSENT

        if request.method == "POST":
            # Honeypot: pretend success so bots learn nothing.
            if request.POST.get("guildid"):
                return self._thanks_redirect(request)

            form = ContactForm(request.POST, consent_label=label)
            if form.is_valid():
                if turnstile_enabled() and not verify_turnstile(
                    request.POST.get("cf-turnstile-response", ""), ip
                ):
                    form.add_error(None, "Spam check failed. Please try again.")
                elif self._rate_limited(ip_hash):
                    form.add_error(
                        None, "Too many messages sent recently. Please try again later."
                    )
                    return self._respond(
                        request, self.template, status=429, form=form
                    )
                else:
                    msg = ContactMessage.objects.create(
                        name=form.cleaned_data["name"],
                        email=form.cleaned_data["email"],
                        subject=form.cleaned_data["subject"],
                        message=form.cleaned_data["message"],
                        consent=True,
                        ip_hash=ip_hash,
                        page=self,
                    )
                    self._notify(msg)
                    return self._thanks_redirect(request)
        else:
            form = ContactForm(consent_label=label)

        return self._respond(request, self.template, form=form)

    @path("thanks/")
    def thanks_view(self, request):
        return self._respond(request, self.thanks_template)

    def _thanks_redirect(self, request):
        return redirect(self.get_url(request) + self.reverse_subpage("thanks_view"))

