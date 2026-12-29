from datetime import timedelta

from django.core.management.base import BaseCommand
from django.utils import timezone

from webikwa_contact_267.models import ContactMessage
from webikwa_contact_267.utils import get_setting

class Command(BaseCommand):
    help = "Delete contact messages older than WEBIKWA_CONTACT['retention_days'] in settings, or 90."

    def add_arguments(self, parser):
        parser.add_argument("--days", type=int, default=None)
        parser.add_argument("--dry-run", action="store_true")

    def handle(self, *args, **opts):
        days = opts["days"] or get_setting("retention_days")
        cutoff = timezone.now() - timedelta(days=days)
        qs = ContactMessage.objects.filter(created_at__lt=cutoff)
        n = qs.count()
        if opts["dry_run"]:
            self.stdout.write(f"Would delete {n} message(s) older than {days} days.")
            return
        qs.delete()
        self.stdout.write(f"Deleted {n} message(s) older than {days} days.")

