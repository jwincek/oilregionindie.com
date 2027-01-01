from django.db.models import Q
from django.db.models.signals import post_delete, pre_delete
from django.dispatch import receiver

from apps.core.account_deletion import account_closing, page_handed_over
from apps.core.models import Notification
from apps.core.suspension import suspension_changed
from apps.creators.models import CreatorProfile
from apps.venues.models import VenueProfile

from .models import BookingRequest, Event
from .notifications import notify_bookings_lost, notify_events_lost


@receiver(suspension_changed)
def hide_or_restore_events(sender, user, suspended, **kwargs):
    """Take a suspended person's events off the site, and put them back after."""
    events = Event.objects.filter(created_by=user)
    if suspended:
        events.filter(is_published=True).update(is_published=False, hidden_by_suspension=True)
        events.filter(awaiting_review=True).update(awaiting_review=False)
    else:
        events.filter(hidden_by_suspension=True).update(is_published=True, hidden_by_suspension=False)


@receiver(page_handed_over)
def keep_events_and_bookings(sender, page, old_owner, new_owner, **kwargs):
    """Leave a page its events, and the booking requests it sent."""
    if sender is CreatorProfile:
        its_events = Q(organizing_creator=page)
        its_requests = Q(creator=page, direction=BookingRequest.Direction.CREATOR_TO_VENUE)
    else:
        its_events = Q(organizing_venue=page) | Q(venue=page)
        its_requests = Q(venue=page, direction=BookingRequest.Direction.VENUE_TO_CREATOR)
    Event.objects.filter(its_events, created_by=old_owner).update(
        created_by=new_owner, hidden_by_suspension=False)
    BookingRequest.objects.filter(its_requests, initiated_by=old_owner).update(initiated_by=new_owner)


@receiver(account_closing)
def say_events_are_gone(sender, user, **kwargs):
    notify_events_lost(user)


@receiver(pre_delete, sender=VenueProfile)
def keep_the_place_of_events(sender, instance, **kwargs):
    """Events at a deleted venue still say where they are, by name."""
    Event.objects.filter(venue=instance).update(venue=None, location_name=instance.name)


@receiver(pre_delete, sender=VenueProfile)
@receiver(pre_delete, sender=CreatorProfile)
def say_bookings_are_gone(sender, instance, **kwargs):
    """Booking requests are deleted with either page, so tell the other side."""
    notify_bookings_lost(instance)


@receiver(post_delete, sender=Event)
def unlink_old_notices(sender, instance, **kwargs):
    """Old notices would lead nowhere, or to a later event with the same address."""
    Notification.objects.filter(url=instance.get_absolute_url()).update(url="")
