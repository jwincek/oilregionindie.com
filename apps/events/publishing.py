"""
What happens when someone publishes an event.

Anyone can list events, so the first one from a brand-new account waits for an
admin. Every view that lets a user publish must go through Publication, which
also tells the venue when somebody else lists an event there.
"""

from datetime import timedelta

from django.db.models import Q
from django.utils import timezone

from apps.core.throttle import too_many_attempts
from apps.creators.models import CreatorProfile
from apps.venues.models import VenueProfile

from .models import Event
from .notifications import (
    notify_admin_event_waiting, notify_event_approved, notify_event_returned,
    notify_venue_listed,
)

# After this long, an account's events no longer wait.
NEW_ACCOUNT_DAYS = 7


def needs_review(user):
    """
    True for a new account that an admin hasn't vouched for yet, either by
    approving an event or by publishing a profile the user runs.
    """
    if user.is_staff or user.date_joined < timezone.now() - timedelta(days=NEW_ACCOUNT_DAYS):
        return False
    if Event.objects.filter(created_by=user, is_published=True).exists():
        return False
    return not any(
        model.objects.filter(
            Q(user=user) | Q(managers=user), publish_status="published",
        ).exists()
        for model in (CreatorProfile, VenueProfile)
    )


class Publication:
    """
    One save of an event by a user. Create it before the form touches the
    event, call prepare() before saving and announce() after.
    """

    def __init__(self, user, event=None):
        self.user = user
        self.was_public = bool(event and event.is_published)
        self.was_waiting = bool(event and event.awaiting_review)
        self.old_venue_id = event.venue_id if event else None

    def prepare(self, event):
        event.awaiting_review = (
            event.is_published and not self.was_public and needs_review(self.user)
        )
        if event.awaiting_review:
            event.is_published = False

    def announce(self, event):
        if event.awaiting_review and not self.was_waiting:
            # Unticking and reticking "published" must not flood the admins.
            if not too_many_attempts("event-review", self.user.pk, limit=5, seconds=3600):
                notify_admin_event_waiting(event)
        if event.is_published and (
            not self.was_public or event.venue_id != self.old_venue_id
        ):
            notify_venue_listed(event, self.user)


def announce_approval(event):
    """Tell the organizer and the venue that a waiting event is now public."""
    notify_event_approved(event)
    notify_venue_listed(event, event.created_by)


def approve(event):
    event.is_published = True  # save() clears awaiting_review
    event.save()
    announce_approval(event)


def return_to_draft(event):
    event.awaiting_review = False
    event.save(update_fields=["awaiting_review", "updated_at"])
    notify_event_returned(event)
