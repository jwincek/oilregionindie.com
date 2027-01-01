"""
Send reminder emails to users who signed up but haven't verified their email.

Usage:
    python manage.py remind_unverified              # Remind users who signed up 24+ hours ago
    python manage.py remind_unverified --hours 48   # Custom threshold
    python manage.py remind_unverified --dry-run    # Preview without sending
"""

from django.core.management.base import BaseCommand

from apps.core.verification_reminders import send_reminders, unverified_addresses


class Command(BaseCommand):
    help = "Send verification reminder to users who haven't confirmed their email"

    def add_arguments(self, parser):
        parser.add_argument(
            "--hours",
            type=int,
            default=24,
            help="Remind users who signed up more than this many hours ago (default: 24)",
        )
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Preview without sending emails",
        )

    def handle(self, *args, **options):
        addresses = unverified_addresses(options["hours"])

        if options["dry_run"]:
            self.stdout.write(f"Would remind {len(addresses)} user(s):")
            for address in addresses:
                self.stdout.write(f"  {address.email} (joined {address.user.date_joined:%Y-%m-%d})")
        else:
            self.stdout.write(self.style.SUCCESS(f"Sent {send_reminders(addresses)} reminder(s)."))
