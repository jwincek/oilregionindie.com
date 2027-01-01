"""
Emails and in-app notifications about bookings, events, and lineups.
"""

from datetime import timedelta
from functools import partial

from django.conf import settings
from django.core.mail import send_mail
from django.db import transaction
from django.db.models import Count, Q
from django.urls import reverse
from django.utils import timezone
from django.utils.formats import date_format
from django.utils.text import Truncator

from apps.core.blocks import is_blocked_between
from apps.core.models import Notification
from apps.core.site_url import site_url

from .models import Event


def notify_booking_status_changed(booking):
    """
    Send an email notification when a booking request is created or responded to.
    Notifies the receiving party.
    """
    creator_name = booking.creator.display_name
    venue_name = booking.venue.name
    site_name = getattr(settings, "WAGTAIL_SITE_NAME", "Oil Region Creative Hub")

    if booking.status == "pending":
        # New request — notify the recipient
        recipient = booking.recipient_email
        if booking.is_creator_initiated:
            subject = f"[{site_name}] Booking request from {creator_name}"
            message = (
                f"{creator_name} has sent a booking request to {venue_name}.\n\n"
                f"Event type: {booking.get_event_type_display()}\n"
                f"Preferred dates: {booking.preferred_dates}\n\n"
                f"Message:\n{booking.message}\n\n"
                f"View and respond to this request in your booking inbox."
            )
        else:
            subject = f"[{site_name}] Booking invitation from {venue_name}"
            message = (
                f"{venue_name} has sent a booking invitation to {creator_name}.\n\n"
                f"Event type: {booking.get_event_type_display()}\n"
                f"Preferred dates: {booking.preferred_dates}\n\n"
                f"Message:\n{booking.message}\n\n"
                f"View and respond to this invitation in your booking inbox."
            )
    elif booking.status in ("accepted", "declined"):
        # Response — notify the initiator
        recipient = booking.initiated_by.email
        status_word = "accepted" if booking.status == "accepted" else "declined"
        if booking.is_creator_initiated:
            subject = f"[{site_name}] {venue_name} {status_word} your booking request"
        else:
            subject = f"[{site_name}] {creator_name} {status_word} your booking invitation"
        message = (
            f"Your booking request has been {status_word}.\n\n"
            f"Creator: {creator_name}\n"
            f"Venue: {venue_name}\n"
        )
        if booking.response_message:
            message += f"\nResponse:\n{booking.response_message}\n"
    else:
        return  # No notification for withdrawn/expired

    managers = _booked_page_managers(booking) if booking.status == "pending" else []

    # One email each, so nobody sees the others' addresses.
    addresses = dict.fromkeys([recipient, *(m.email for m in managers)])
    for address in filter(None, addresses):
        send_mail(
            subject=subject,
            message=message,
            from_email=None,
            recipient_list=[address],
            fail_silently=True,
        )
    if not recipient and not managers:
        return

    # Also create an in-app notification
    if booking.status == "pending":
        # Notify the recipient
        if booking.is_creator_initiated:
            notif_recipient = booking.venue.user
            notif_message = f"{creator_name} sent a booking request to {venue_name}"
        else:
            notif_recipient = booking.creator.user
            notif_message = f"{venue_name} sent a booking invitation to {creator_name}"
    elif booking.status in ("accepted", "declined"):
        notif_recipient = booking.initiated_by
        status_word = "accepted" if booking.status == "accepted" else "declined"
        notif_message = f"Your booking with {creator_name} & {venue_name} was {status_word}"
    else:
        return

    for person in [notif_recipient, *managers]:
        Notification.objects.create(
            recipient=person,
            actor=booking.initiated_by if booking.status == "pending" else None,
            notification_type=Notification.NotificationType.BOOKING,
            message=notif_message,
            url=f"/events/bookings/{booking.pk}/",
        )


def _booked_page_managers(booking):
    """People who help run the page a new request is for, besides its owner."""
    page = booking.venue if booking.is_creator_initiated else booking.creator
    others = page.managers.filter(is_active=True).exclude(
        pk__in=[pk for pk in (page.user_id, booking.initiated_by_id) if pk])
    return [m for m in others if not is_blocked_between(m, booking.initiated_by)]


def _event_follower_profiles(event):
    """UserProfiles following either organizing profile of an event."""
    profiles = set()
    if event.organizing_creator:
        profiles.update(event.organizing_creator.followers.all())
    if event.organizing_venue:
        profiles.update(event.organizing_venue.followers.all())
    return profiles


def _event_notify_users(event, followers=True):
    """
    Users to notify when an event changes: followers of the organizing
    profiles, anyone who RSVP'd to this specific event (issue #85), and the
    performers on its lineup, other than whoever runs the event.
    Deduped — a follower who also RSVP'd is notified once.

    Pass followers=False for an event that wasn't public before the change:
    followers haven't seen it, and may not be able to open it.
    """
    users = {p.user for p in _event_follower_profiles(event)} if followers else set()
    users.update(r.user for r in event.rsvps.select_related("user"))
    slots = event.slots.exclude(status="cancelled").filter(creator__user__isnull=False)
    users.update(
        s.creator.user for s in slots.select_related("creator__user")
        if s.creator.user_id != event.created_by_id
    )
    return users


# Most notices about one event, or from one organizer, that a person gets in a
# day. Edits are free, so without this someone could flood an inbox. The event
# page always shows the latest.
DAILY_NOTICES = 6


def _recent_event_notices(**filters):
    return Notification.objects.filter(
        notification_type=Notification.NotificationType.EVENT,
        created_at__gte=timezone.now() - timedelta(days=1), **filters,
    )


def _host(event):
    """The venue's owner, unless this is the venue's own event."""
    venue = event.venue
    if venue and venue.user_id and not venue.can_be_edited_by(event.created_by):
        return {venue.user}
    return set()


def _announce(event, message, skip=(), also=(), followers=True):
    """Tell everyone following an event, apart from those told a lot today."""
    url = event.get_absolute_url()
    enough = set(
        _recent_event_notices(url=url).values("recipient")
        .annotate(n=Count("pk")).filter(n__gte=DAILY_NOTICES)
        .values_list("recipient", flat=True)
    )
    also = set(also) if followers else set()  # A venue isn't told of a draft either.
    for user in _event_notify_users(event, followers) | also:
        if user not in skip and user.pk not in enough:
            _tell(user, message, url)


def notify_event_status_changed(event, followers=True, actor=None):
    """
    In-app notification to followers, RSVPs, performers and the venue when
    an event is cancelled or postponed (issues #20, #85).
    """
    _announce(
        event, f'"{event.title}" has been {event.get_status_display().lower()}',
        also=_host(event), followers=followers, skip={actor},
    )


def notify_event_rescheduled(event, old_start, followers=True, actor=None):
    """
    Tell followers, RSVPs, performers and the venue that the start changed.
    The form drops seconds, so only a change of a minute or more counts.
    """
    if event.status == event.Status.CANCELLED or event.start_datetime < timezone.now():
        return
    old, new = (
        date_format(timezone.localtime(moment), "D, M j, Y, g:i A")
        for moment in (old_start, event.start_datetime)
    )
    if old != new:
        _announce(
            event, f'"{event.title}" is now on {new} (was {old})',
            also=_host(event), followers=followers, skip={actor},
        )


def _dated(event):
    when = date_format(timezone.localtime(event.start_datetime), "D, M j, Y, g:i A")
    return f'"{Truncator(event.title).chars(120)}" ({when})'


def _people_losing(event):
    """
    Who should hear that an event is being deleted: the people who run it, those
    who planned to come, and those who were only put on the bill or host it.
    The last two are empty unless the event was still to come. Followers aren't
    included: most never saw it, and someone clearing out test events shouldn't
    bother them.
    """
    pages = filter(None, [event.organizing_creator, event.organizing_venue])
    runners = {event.created_by, *(page.user for page in pages)} - {None}
    if event.is_over or event.status == event.Status.CANCELLED:
        return runners, set(), set()
    planning = {r.user for r in event.rsvps.select_related("user")}
    invited = _event_notify_users(event, followers=False)
    if event.is_published:
        invited |= _host(event)
    return runners, planning, invited - planning - runners


def notify_event_deleted(event, actor):
    """Call before deleting one event."""
    runners, planning, invited = _people_losing(event)
    message = f"{_dated(event)} was deleted by its organizer"
    if not event.is_over and event.status != event.Status.CANCELLED:
        message += ", so it may not be happening. Check with them before you go."
    # These didn't ask to hear about it, so one person can't flood them.
    invited = {
        user for user in invited
        if _recent_event_notices(recipient=user, actor=actor).count() < DAILY_NOTICES
    }
    for user in (runners | planning | invited) - {actor}:
        Notification.objects.create(
            recipient=user, actor=actor, message=message,
            notification_type=Notification.NotificationType.EVENT,
        )


def notify_events_lost(organizer):
    """
    Someone is deleting their account, and the events they added go with it.
    One notice each, however many events a person was part of.
    """
    lost = {}
    events = Event.objects.filter(Event.not_over(), created_by=organizer).exclude(
        status=Event.Status.CANCELLED,
    ).select_related("venue__user", "organizing_creator__user", "organizing_venue__user")
    for event in events:
        for user in set().union(*_people_losing(event)) - {organizer}:
            lost.setdefault(user, []).append(event)
    for user, theirs in lost.items():
        names = ", ".join(map(_dated, theirs[:2]))
        if len(theirs) > 2:
            names += f", and {len(theirs) - 2} more"
        it = "it may not be happening" if len(theirs) == 1 else "they may not be happening"
        _tell(user, f"The organizer left the hub, so {names} {'was' if len(theirs) == 1 else 'were'} "
                    f"removed here. Check before you go: {it}.", "")


def notify_event_relocated(event, old_location, followers=True, actor=None):
    """
    In-app notification to followers, RSVPs and performers when an event moves
    (issues #44, #85) — the rain-out that relocates rather than cancels.
    """
    _announce(
        event, f'"{event.title}" has moved to {event.location_display} (was {old_location})',
        followers=followers, skip={actor})


def notify_lineup_change(slot, verb, actor=None):
    """
    Tell the affected creator their place on a public bill changed
    (issue #44): added, removed, or cancelled. Guest performers and
    unclaimed profiles have no account to notify, and people aren't
    notified about their own actions.
    """
    if not slot.creator or not slot.creator.user:
        return
    if actor is not None and slot.creator.user == actor:
        return
    if actor is not None and _recent_event_notices(
        recipient=slot.creator.user, actor=actor,
    ).count() >= DAILY_NOTICES:
        return  # The slot still shows on their My Events page.

    messages = {
        "added": f'You’ve been added to the lineup for "{slot.event.title}"',
        "removed": f'You’ve been removed from the lineup for "{slot.event.title}"',
        "cancelled": f'Your slot at "{slot.event.title}" was cancelled',
    }
    if slot.status == "pending":
        messages["added"] += ". Please confirm, or take yourself off."
    Notification.objects.create(
        recipient=slot.creator.user,
        actor=actor,
        notification_type=Notification.NotificationType.EVENT,
        message=messages[verb][:500],
        url=slot.event.get_absolute_url(),
    )


def _tell(user, message, url):
    Notification.objects.create(
        recipient=user,
        notification_type=Notification.NotificationType.EVENT,
        message=message[:500],
        url=url,
    )


def notify_slot_answered(slot, confirmed, actor):
    """Tell the organizer whether a performer confirmed or came off the bill."""
    organizer = slot.event.created_by
    if organizer == actor:
        return
    answer = "confirmed their slot at" if confirmed else "took themselves off the lineup for"
    _tell(organizer, f'{slot.performer_name} {answer} "{slot.event.title}"',
          slot.event.get_absolute_url())


def notify_venue_listed(event, actor):
    """
    Tell a venue that someone else listed an event there, so it can object.
    Once per event, however often it is unpublished and published again.
    """
    venue = event.venue
    if not venue or not venue.user or venue.can_be_edited_by(actor):
        return
    if is_blocked_between(actor, venue.user):
        return
    message = (
        f'"{event.title}" was listed at {venue.name}. '
        "If that's wrong, you can remove it from your page."
    )
    url = event.get_absolute_url()
    if not Notification.objects.filter(
        recipient=venue.user, url=url, message__contains=f"was listed at {venue.name}",
    ).exists():
        _tell(venue.user, message, url)


def notify_removed_by_venue(event, venue):
    """Tell the organizer, and anyone who planned to come."""
    url = event.get_absolute_url()
    _tell(
        event.created_by,
        f'{venue.name} removed "{event.title}" from its page. Edit the event to choose another place.',
        url,
    )
    _announce(
        event, f'"{event.title}" is no longer at {venue.name}. Check back for a new location.',
        skip={event.created_by},
    )


def notify_event_approved(event):
    _tell(event.created_by, f'"{event.title}" was approved and is now public', event.get_absolute_url())


def notify_event_returned(event):
    _tell(
        event.created_by,
        f'"{event.title}" wasn\'t approved, so it is a draft again. Contact us if you have questions.',
        event.get_absolute_url(),
    )


def notify_admin_event_waiting(event):
    """Email the admins that a new account's event needs a look."""
    admin_emails = [email for _, email in getattr(settings, "ADMINS", [])]
    if not admin_emails:
        return
    site_name = getattr(settings, "WAGTAIL_SITE_NAME", "Oil Region Creative Hub")
    admin_path = reverse("admin:events_event_change", args=[event.pk])
    title = " ".join(event.title.split())
    send_mail(
        subject=f"[{site_name}] Event waiting for approval: {title}",
        message=(
            f"A new account published an event. It stays hidden until you approve it.\n\n"
            f"Title: {title}\n"
            f"Place: {event.location_display or '(none)'}\n"
            f"Submitted by: {event.created_by.email}\n\n"
            f"See it: {site_url(event.get_absolute_url())}\n"
            f"Approve it: {site_url(admin_path)}"
        ),
        from_email=None,
        recipient_list=admin_emails,
        fail_silently=True,
    )


def notify_bookings_lost(page):
    """
    Tell the other side of each open or agreed booking that this page is about
    to be deleted. One note per page, however many bookings they have. An agreed
    booking is also worth an email, because somebody may be expecting a show.
    """
    bookings = page.booking_requests.filter(
        Q(status="pending")
        | Q(status="accepted", resulting_event=None)
        | Q(status="accepted", resulting_event__in=Event.objects.filter(Event.not_over()))
    ).select_related("creator__user", "venue__user")
    others = {}
    for booking in bookings:
        other = booking.venue if booking.creator_id == page.pk else booking.creator
        others[other] = others.get(other, False) or booking.status == "accepted"

    site_name = settings.WAGTAIL_SITE_NAME
    name = Truncator(page).chars(80)  # a notification holds 500 characters
    for other, agreed in others.items():
        theirs = Truncator(other).chars(80)
        if agreed:
            message = (
                f"{name} is no longer on the hub, so its booking with {theirs} was removed here. "
                f"If you agreed on a date, check with them directly that it still stands."
            )
        else:
            message = f"{name} is no longer on the hub, so its booking request with {theirs} was removed."
        people = {other.user, *other.managers.filter(is_active=True)} - {page.user, None}
        for person in people:
            Notification.objects.create(
                recipient=person,
                notification_type=Notification.NotificationType.BOOKING,
                message=message,
            )
        if agreed and other.user in people and other.user.email:
            transaction.on_commit(partial(
                send_mail,
                subject=f"[{site_name}] Your booking with {name}",
                message=f"{message}\n\n{site_name}",
                from_email=None,
                recipient_list=[other.user.email],
                fail_silently=True,
            ))
