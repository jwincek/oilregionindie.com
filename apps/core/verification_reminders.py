"""Reminding people who signed up but never confirmed their email address."""

from datetime import timedelta

from django.conf import settings
from django.utils import timezone

from .mail import send_site_mail

GIVE_UP_AFTER = timedelta(days=7)  # they're probably gone


def unverified_addresses(hours=24):
    """Addresses of people who joined more than ``hours`` ago and confirmed none."""
    from allauth.account.models import EmailAddress

    now = timezone.now()
    return EmailAddress.objects.filter(
        verified=False,
        user__date_joined__lt=now - timedelta(hours=hours),
        user__date_joined__gt=now - GIVE_UP_AFTER,
    ).exclude(
        user_id__in=EmailAddress.objects.filter(verified=True).values_list("user_id", flat=True),
    ).select_related("user")


def send_reminders(addresses):
    """Returns how many were sent."""
    sent = 0
    for address in addresses:
        send_site_mail(
            "Don't forget to verify your email",
            f"Hi!\n\n"
            f"You signed up for {settings.WAGTAIL_SITE_NAME} but haven't verified your email address yet. "
            f"Without verification, you won't be able to create a profile or interact with the community.\n\n"
            f"Check your inbox for the original verification email, or sign in to request a new one.\n\n"
            f"If you didn't sign up, you can ignore this message.",
            [address.email], signed=True,
        )
        sent += 1
    return sent
