"""
Copying an event to a new date, for weekly open mics and monthly markets.

The copy starts as a filled-in create form, so the organizer checks it before
anything is saved. RSVPs, status, and series membership belong to the
original and are not copied.
"""

from datetime import timedelta

from django.utils import timezone

from apps.core.blocks import is_blocked_between

from .models import EventSlot
from .notifications import notify_lineup_change

COPIED_FIELDS = (
    "title", "event_type", "venue", "location_name", "description",
    "doors_time", "is_free", "ticket_url", "ages", "poster_image", "is_virtual",
    "stream_url",
)
PLACE_FIELDS = ("street", "city", "state")
MAP_FIELDS = ("zip_code", "country", "latitude", "longitude", "coordinates_manual")


def suggested_times(event):
    """
    The same weekday and local time in the next week that is still ahead.
    Works in local time so 7 PM stays 7 PM across a clock change.
    """
    start = timezone.localtime(event.start_datetime).replace(tzinfo=None)
    now = timezone.localtime().replace(tzinfo=None)
    shift = timedelta(weeks=1)
    if start + shift <= now:
        shift = timedelta(weeks=(now - start) // timedelta(weeks=1) + 1)
    end = None
    if event.end_datetime:
        end = timezone.localtime(event.end_datetime).replace(tzinfo=None) + shift
    return (
        timezone.make_aware(start + shift),
        timezone.make_aware(end) if end else None,
    )


def initial_data(event):
    """Values for EventForm(initial=...)."""
    data = {name: getattr(event, name) for name in COPIED_FIELDS}
    data["start_datetime"], data["end_datetime"] = suggested_times(event)
    if event.ticket_price_cents:
        data["price_dollars"] = event.ticket_price_cents / 100
    if event.location_address:
        for name in PLACE_FIELDS:
            data[f"location_{name}"] = getattr(event.location_address, name)
    return data


def set_organizers(copy, source, user):
    """Keep the original organizers, but only those the user may act for."""
    for name in ("organizing_creator", "organizing_venue"):
        profile = getattr(source, name)
        if profile and profile.can_be_edited_by(user):
            setattr(copy, name, profile)
    if not copy.organizing_venue and copy.venue and copy.venue.can_be_edited_by(user):
        copy.organizing_venue = copy.venue


def copy_map_pin(copy, source):
    """Keep the original's map position if the address wasn't changed."""
    old, new = source.location_address, copy.location_address
    if not (old and new):
        return
    if all(getattr(old, name) == getattr(new, name) for name in PLACE_FIELDS):
        for name in MAP_FIELDS:
            setattr(new, name, getattr(old, name))
        new.save()


def copy_lineup(copy, source, user):
    """
    Add the original's performers as unconfirmed: they haven't agreed to the
    new date. Skips cancelled slots, hidden profiles, and blocked users.
    """
    for slot in source.lineup:
        if slot.status == EventSlot.Status.CANCELLED:
            continue
        if slot.creator and (
            slot.creator.publish_status != "published"
            or is_blocked_between(user, slot.creator.user)
        ):
            continue
        new_slot = EventSlot.objects.create(
            event=copy,
            creator=slot.creator,
            guest_name=slot.guest_name,
            start_time=slot.start_time,
            end_time=slot.end_time,
            venue_area=slot.venue_area if copy.venue_id == source.venue_id else None,
            set_description=slot.set_description,
            sort_order=slot.sort_order,
            status=EventSlot.Status.PENDING,
        )
        notify_lineup_change(new_slot, "added", actor=user)
