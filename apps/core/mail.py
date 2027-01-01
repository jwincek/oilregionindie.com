"""
Every email the hub writes itself goes through here, so they all carry the
site's name in the same way.
"""

from django.conf import settings
from django.core.mail import send_mail


def admin_emails():
    return [email for _, email in settings.ADMINS]


def send_site_mail(subject, message, to, *, signed=False, fail_silently=True):
    """
    Send one email from the site. Everyone in ``to`` can see the others'
    addresses, so call this once for each member. ``signed`` ends the message
    with the site's name.
    """
    site_name = settings.WAGTAIL_SITE_NAME
    send_mail(
        subject=f"[{site_name}] {subject}",
        message=f"{message}\n\n{site_name}" if signed else message,
        from_email=None,  # uses DEFAULT_FROM_EMAIL
        recipient_list=to,
        fail_silently=fail_silently,
    )


def mail_site_admins(subject, message):
    """Email the people in DJANGO_ADMINS, if there are any."""
    if emails := admin_emails():
        send_site_mail(subject, message, emails)
