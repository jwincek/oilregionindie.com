"""
Who may publish an opportunity, and who hears about it.

Like events, the first one from a brand-new account waits for an admin. Views
that save an opportunity must go through submit().
"""

from django.conf import settings
from django.core.mail import send_mail
from django.urls import reverse

from apps.core.models import Notification
from apps.core.newcomers import is_unvouched
from apps.core.site_url import site_url
from apps.core.throttle import too_many_attempts

from .models import Opportunity

Status = Opportunity.Status


def needs_review(user):
    return is_unvouched(user) and not Opportunity.objects.filter(
        posted_by=user, status=Status.PUBLISHED).exists()


def submit(opportunity, user):
    """Save what the user wrote. It may have to wait for an admin."""
    was_waiting = False
    if opportunity._state.adding:
        opportunity.posted_by = user
        opportunity.status = Status.WAITING if needs_review(user) else Status.PUBLISHED
    else:
        was_waiting = opportunity.status == Status.WAITING
        # One that an admin turned down needs another look, however old the account.
        if opportunity.status == Status.DECLINED:
            opportunity.status = Status.WAITING
    opportunity.save()
    if opportunity.status == Status.WAITING and not was_waiting:
        if not too_many_attempts("opportunity-review", user.pk, limit=5, seconds=3600):
            _notify_admins(opportunity)


def approve(opportunity):
    opportunity.status = Status.PUBLISHED
    opportunity.save(update_fields=["status", "updated_at"])
    tell_poster(opportunity)


def decline(opportunity):
    opportunity.status = Status.DECLINED
    opportunity.save(update_fields=["status", "updated_at"])
    tell_poster(opportunity)


def tell_poster(opportunity):
    """Tell the poster what an admin decided."""
    if opportunity.status == Status.PUBLISHED:
        message = f'"{opportunity.title}" was approved and is now public'
    else:
        message = (f'"{opportunity.title}" wasn\'t approved. You can change it and send it '
                   "again, or contact us if you have questions.")
    Notification.objects.create(
        recipient=opportunity.posted_by,
        notification_type=Notification.NotificationType.OPPORTUNITY,
        message=message,
        url=opportunity.get_absolute_url(),
    )


def _notify_admins(opportunity):
    admin_emails = [email for _, email in getattr(settings, "ADMINS", [])]
    if not admin_emails:
        return
    title = " ".join(opportunity.title.split())
    admin_path = reverse("admin:community_opportunity_change", args=[opportunity.pk])
    send_mail(
        subject=f"[{settings.WAGTAIL_SITE_NAME}] Opportunity waiting for approval: {title}",
        message=(
            f"A new account posted an opportunity. It stays hidden until you approve it.\n\n"
            f"Title: {title}\n"
            f"Offered by: {opportunity.organization}\n"
            f"Submitted by: {opportunity.posted_by.email}\n\n"
            f"See it: {site_url(opportunity.get_absolute_url())}\n"
            f"Approve it: {site_url(admin_path)}"
        ),
        from_email=None,
        recipient_list=admin_emails,
        fail_silently=True,
    )
