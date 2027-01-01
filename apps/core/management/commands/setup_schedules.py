"""
Set up recurring Django Q schedules for the platform.

Usage:
    python manage.py setup_schedules
"""

from django.core.management.base import BaseCommand
from django_q.models import Schedule


class Command(BaseCommand):
    help = "Create or update recurring Django Q task schedules"

    def handle(self, *args, **options):
        # Weekly email digest — every Monday at 9:00 AM
        schedule, created = Schedule.objects.update_or_create(
            name="weekly-email-digest",
            defaults={
                "func": "apps.hub.tasks.send_weekly_digests",
                "schedule_type": Schedule.WEEKLY,
                "repeats": -1,
            },
        )
        status = "Created" if created else "Updated"
        self.stdout.write(self.style.SUCCESS(
            f"  [{status}] Weekly email digest schedule"
        ))

        # Daily booking expiration — expire pending bookings older than 30 days
        schedule, created = Schedule.objects.update_or_create(
            name="daily-booking-expiration",
            defaults={
                "func": "apps.events.tasks.expire_old_bookings",
                "schedule_type": Schedule.DAILY,
                "repeats": -1,
            },
        )
        status = "Created" if created else "Updated"
        self.stdout.write(self.style.SUCCESS(
            f"  [{status}] Daily booking expiration schedule"
        ))

        # Hourly fan notices — new events from followed pages, and reminders
        # the day before an event. Both decide for themselves who is due one.
        schedule, created = Schedule.objects.update_or_create(
            name="hourly-fan-notices",
            defaults={
                "func": "apps.events.tasks.send_fan_notices",
                "schedule_type": Schedule.HOURLY,
                "repeats": -1,
            },
        )
        status = "Created" if created else "Updated"
        self.stdout.write(self.style.SUCCESS(
            f"  [{status}] Hourly fan notices schedule"
        ))

        # Daily email verification reminder
        schedule, created = Schedule.objects.update_or_create(
            name="daily-verification-reminder",
            defaults={
                "func": "apps.core.tasks.remind_unverified_users",
                "schedule_type": Schedule.DAILY,
                "repeats": -1,
            },
        )
        status = "Created" if created else "Updated"
        self.stdout.write(self.style.SUCCESS(
            f"  [{status}] Daily verification reminder schedule"
        ))

        # Daily geocoding sweep — new addresses appear on the map without
        # anyone running geocode_addresses by hand (issue #36)
        schedule, created = Schedule.objects.update_or_create(
            name="daily-geocode-addresses",
            defaults={
                "func": "apps.core.tasks.geocode_pending_addresses",
                "schedule_type": Schedule.DAILY,
                "repeats": -1,
            },
        )
        status = "Created" if created else "Updated"
        self.stdout.write(self.style.SUCCESS(
            f"  [{status}] Daily address geocoding schedule"
        ))

        # Daily data-retention prune — age out routine change-history and
        # stale notifications; safety records persist in ModerationEvent (#93)
        schedule, created = Schedule.objects.update_or_create(
            name="daily-data-retention",
            defaults={
                "func": "apps.core.tasks.prune_old_data",
                "schedule_type": Schedule.DAILY,
                "repeats": -1,
            },
        )
        status = "Created" if created else "Updated"
        self.stdout.write(self.style.SUCCESS(
            f"  [{status}] Daily data-retention prune schedule"
        ))

        self.stdout.write(self.style.SUCCESS("\nSchedules configured."))
        self.stdout.write("Run 'python manage.py qcluster' to start processing.")
