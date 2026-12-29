from django.utils.functional import cached_property
from wagtail.admin.panels import FieldPanel
from wagtail.permission_policies import ModelPermissionPolicy
from wagtail.snippets.models import register_snippet
from wagtail.snippets.views.snippets import SnippetViewSet

from .models import ContactMessage


class NoAddPermissionPolicy(ModelPermissionPolicy):
    """Messages come from visitors; nobody (not even a superuser) adds them by hand."""

    def user_has_permission(self, user, action):
        if action == "add":
            return False
        return super().user_has_permission(user, action)

    def user_has_any_permission(self, user, actions):
        return any(self.user_has_permission(user, a) for a in actions)


class ContactMessageViewSet(SnippetViewSet):
    model = ContactMessage
    icon = "mail"
    menu_label = "Contact messages"
    menu_order = 400
    add_to_admin_menu = True
    list_display = ["name", "email", "subject", "created_at", "handled"]
    list_filter = ["handled", "created_at"]
    ordering = ["-created_at"]

    # Everything except "handled" is read-only: nobody should be editing what a
    # visitor wrote. Deleting (e.g. for a deletion request) is still allowed.
    panels = [
        FieldPanel("name", read_only=True),
        FieldPanel("email", read_only=True),
        FieldPanel("subject", read_only=True),
        FieldPanel("message", read_only=True),
        FieldPanel("consent", read_only=True),
        FieldPanel("created_at", read_only=True),
        FieldPanel("page", read_only=True),
        FieldPanel("ip_hash", read_only=True),
        FieldPanel("handled"),
    ]



try:  # Wagtail 7+/8: the supported way to attach a custom policy
    from wagtail.permissions import register_permission_policy

    register_permission_policy(ContactMessage, NoAddPermissionPolicy(ContactMessage))
except ImportError:  # Wagtail 6.x
    ContactMessageViewSet.permission_policy = cached_property(
        lambda self: NoAddPermissionPolicy(self.model)
    )
    ContactMessageViewSet.permission_policy.__set_name__(
        ContactMessageViewSet, "permission_policy"
    )

register_snippet(ContactMessageViewSet)

