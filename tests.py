import time
from datetime import timedelta
from io import StringIO
from unittest import mock

from django.contrib.auth import get_user_model
from django.core import mail, signing
from django.core.exceptions import ImproperlyConfigured
from django.core.management import call_command
from django.test import RequestFactory, TestCase, override_settings
from django.utils import timezone
from wagtail.models import Page

from .forms import SALT
from .models import ContactMessage, ContactPage
from .utils import DEFAULTS, client_ip, get_setting

def _payload(**over):
    data = {
        "name": "Ada",
        "email": "ada@example.com",
        "subject": "Hi",
        "message": "Hello, this is a real message.",
        "consent": "on",
        "guildid": "",
        "ts": signing.dumps(int(time.time()) - 10, salt=SALT),
    }
    data.update(over)
    return data


@override_settings(
    TURNSTILE_SITE_KEY="",
    TURNSTILE_SECRET_KEY="",
    WEBIKWA_CONTACT={"notify_email": None},
    ALLOWED_HOSTS=["*"],
)
class ContactPageTests(TestCase):
    def setUp(self):
        home = Page.objects.get(depth=2)
        self.page = home.add_child(
            instance=ContactPage(title="Contact", slug="contact", intro="<p>Hi</p>")
        )
        self.url = self.page.url
        self.thanks = self.url + "thanks/"

    def test_get_renders_form_with_fresh_token(self):
        r = self.client.get(self.url)
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, 'name="ts"')
        self.assertIn("no-cache", r["Cache-Control"])

    def test_valid_submission_saved_and_redirects(self):
        r = self.client.post(self.url, _payload())
        self.assertRedirects(r, self.thanks)
        m = ContactMessage.objects.get()
        self.assertEqual(m.page_id, self.page.pk)
        self.assertEqual(len(m.ip_hash), 64)
        self.assertNotIn("127.0.0.1", m.ip_hash)
        self.assertEqual(self.client.get(self.thanks).status_code, 200)

    def test_honeypot_silently_drops(self):
        r = self.client.post(self.url, _payload(guildid="1"))
        self.assertRedirects(r, self.thanks)
        self.assertEqual(ContactMessage.objects.count(), 0)

    def test_too_fast_rejected(self):
        r = self.client.post(
            self.url, _payload(ts=signing.dumps(int(time.time()), salt=SALT))
        )
        self.assertEqual(r.status_code, 200)
        self.assertEqual(ContactMessage.objects.count(), 0)

    def test_forged_and_expired_ts_rejected_and_rerender_has_fresh_token(self):
        for bad in ("forged", ""):
            r = self.client.post(self.url, _payload(ts=bad))
            self.assertEqual(r.status_code, 200)
            self.assertEqual(ContactMessage.objects.count(), 0)
            # the re-rendered form carries a new, valid token
            token = r.context["form"].fresh_ts
            self.assertTrue(signing.loads(token, salt=SALT, max_age=60))

    def test_consent_required(self):
        data = _payload()
        del data["consent"]
        self.client.post(self.url, data)
        self.assertEqual(ContactMessage.objects.count(), 0)

    @override_settings(WEBIKWA_CONTACT={"max_per_ip_per_halfhour": 2})
    def test_rate_limit(self):
        for _ in range(2):
            self.client.post(self.url, _payload())
        r = self.client.post(self.url, _payload())
        self.assertEqual(r.status_code, 429)
        self.assertEqual(ContactMessage.objects.count(), 2)

#    @override_settings(TURNSTILE_SITE_KEY="k", TURNSTILE_SECRET_KEY="s")
#    def test_turnstile(self):
#        self.assertContains(self.client.get(self.url), 'data-sitekey="k"')
#        with mock.patch("webikwa_contact_267.models.verify_turnstile", return_value=False):
#            self.client.post(self.url, _payload())
#        self.assertEqual(ContactMessage.objects.count(), 0)
#        with mock.patch("webikwa_contact_267.models.verify_turnstile", return_value=True):
#            self.client.post(self.url, _payload())
#        self.assertEqual(ContactMessage.objects.count(), 1)

    @override_settings(WEBIKWA_CONTACT={"notify_email": "owner@example.com"})
    def test_notification_has_body_by_default(self):
        self.client.post(self.url, _payload())
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn("real message", mail.outbox[0].body)
        self.assertEqual(mail.outbox[0].reply_to, ["ada@example.com"])

    @override_settings(WEBIKWA_CONTACT={"notify_email": "owner@example.com", "email_include_body": False})
    def test_notification_has_no_body_if_include_false(self):
        self.client.post(self.url, _payload())
        self.assertEqual(len(mail.outbox), 1)
        self.assertNotIn("real message", mail.outbox[0].body)
        self.assertEqual(mail.outbox[0].reply_to, ["ada@example.com"])

    def test_page_level_notify_email_overrides_setting(self):
        self.page.notify_email = "page@example.com"
        self.page.save()
        self.client.post(self.url, _payload())
        self.assertEqual(mail.outbox[0].to, ["page@example.com"])

    def test_other_methods_rejected(self):
        self.assertEqual(self.client.put(self.url).status_code, 405)

    def test_editor_preview_works(self):
        r = self.page.make_preview_request()
        self.assertEqual(r.status_code, 200)


@override_settings(ALLOWED_HOSTS=["*"])
class AdminAndPurgeTests(TestCase):
    def setUp(self):
        self.admin = get_user_model().objects.create_superuser("a", "a@x.com", "pw")
        self.client.force_login(self.admin)
        self.msg = ContactMessage.objects.create(
            name="N", email="n@example.com", message="m" * 12, consent=True
        )

    def test_listing_and_edit_views_load(self):
        self.assertEqual(self.client.get("/admin/snippets/webikwa_contact_267/contactmessage/").status_code, 200)
        r = self.client.get(f"/admin/snippets/webikwa_contact_267/contactmessage/edit/{self.msg.pk}/")
        self.assertEqual(r.status_code, 200)

    def test_add_forbidden_even_for_superuser(self):
        r = self.client.get("/admin/snippets/webikwa_contact_267/contactmessage/add/")
        self.assertIn(r.status_code, (302, 403))
        if r.status_code == 302:
            self.assertNotIn("/add/", r["Location"])

    def test_purge(self):
        ContactMessage.objects.filter(pk=self.msg.pk).update(
            created_at=timezone.now() - timedelta(days=100)
        )
        recent = ContactMessage.objects.create(
            name="R", email="r@example.com", message="r" * 12, consent=True
        )
        out = StringIO()
        call_command("purge_contact_messages", "--dry-run", stdout=out)
        self.assertEqual(ContactMessage.objects.count(), 2)
        call_command("purge_contact_messages", stdout=out)
        self.assertEqual(list(ContactMessage.objects.all()), [recent])

class ClientIpTests(TestCase):
    def _req(self, xff=None, remote="10.0.0.1"):
        extra = {"REMOTE_ADDR": remote}
        if xff is not None:
            extra["HTTP_X_FORWARDED_FOR"] = xff
        return RequestFactory().get("/", **extra)

    @override_settings(WEBIKWA_CONTACT={})
    def test_default_ignores_header(self):
        self.assertEqual(client_ip(self._req("1.1.1.1")), "10.0.0.1")

    @override_settings(WEBIKWA_CONTACT={"trusted_proxy_count": 0})
    def test_zero_ignores_header(self):
        self.assertEqual(client_ip(self._req("1.1.1.1")), "10.0.0.1")

    @override_settings(WEBIKWA_CONTACT={"trusted_proxy_count": 1})
    def test_one_proxy_uses_last_entry_not_forged_ones(self):
        self.assertEqual(client_ip(self._req("6.6.6.6, 2.2.2.2")), "2.2.2.2")
        self.assertEqual(client_ip(self._req("2.2.2.2")), "2.2.2.2")

    @override_settings(WEBIKWA_CONTACT={"trusted_proxy_count": 2})
    def test_two_proxies_uses_second_from_last(self):
        # visitor forged 6.6.6.6; Cloudflare appended the real client;
        # our proxy appended Cloudflare's address
        self.assertEqual(
            client_ip(self._req("6.6.6.6, 2.2.2.2, 173.245.48.1")), "2.2.2.2"
        )

    @override_settings(WEBIKWA_CONTACT={"trusted_proxy_count": 2})
    def test_short_or_missing_header_falls_back_to_remote_addr(self):
        self.assertEqual(client_ip(self._req("2.2.2.2")), "10.0.0.1")
        self.assertEqual(client_ip(self._req(None)), "10.0.0.1")
        self.assertEqual(client_ip(self._req("")), "10.0.0.1")

    @override_settings(WEBIKWA_CONTACT={"trusted_proxy_count": 1})
    def test_whitespace_and_empty_entries_ignored(self):
        self.assertEqual(client_ip(self._req(" 2.2.2.2 , ")), "2.2.2.2")
class SettingsTests(TestCase):
    @override_settings()
    def test_defaults_when_dict_missing(self):
        from django.conf import settings

        if hasattr(settings, "WEBIKWA_CONTACT"):
            del settings.WEBIKWA_CONTACT
        for key, value in DEFAULTS.items():
            self.assertEqual(get_setting(key), value)

    @override_settings(WEBIKWA_CONTACT={"retention_days": 365})
    def test_partial_dict_merges_with_defaults(self):
        self.assertEqual(get_setting("retention_days"), 365)
        self.assertEqual(get_setting("max_per_ip_per_halfhour"), DEFAULTS["max_per_ip_per_halfhour"])

    @override_settings(WEBIKWA_CONTACT={"retenton_days": 365})
    def test_typo_in_settings_dict_raises(self):
        with self.assertRaises(ImproperlyConfigured):
            get_setting("retention_days")

    def test_unknown_name_requested_by_code_raises(self):
        with self.assertRaises(KeyError):
            get_setting("CONTACT_NOTIFY_EMAIL")

