"""
Notices for fans: a page they follow has a new event, and an event they plan to
see is tomorrow. Both run every hour from tasks.py, so it doesn't matter how an
event became public, and a run that was missed or cut short is made up later.
"""

from collections import defaultdict
from datetime import datetime, time, timedelta

from django.db import transaction
from django.db.models import F, Q
from django.urls import reverse
from django.utils import timezone
from django.utils.formats import date_format
from django.utils.text import Truncator

from apps.core.mail import send_site_mail
from apps.core.models import Notification, UserProfile
from apps.core.site_url import site_url

from .models import BookingRequest, Event, EventRSVP, EventSlot
from .notifications import _dated

# Most notices about new events that one person gets in a day.
DAILY_NEW_EVENT_NOTICES = 3
# Reminders go out between these local hours.
REMINDER_HOURS = range(10, 21)

NEW_EVENT = Notification.NotificationType.NEW_EVENT
REMINDER = Notification.NotificationType.REMINDER


def _reachable():
    return UserProfile.objects.filter(is_suspended=False, user__is_active=True)


def _venue_agreed(event):
    """Anyone can list an event at a venue, which mustn't be a way to reach its followers."""
    return event.venue.can_be_edited_by(event.created_by) or BookingRequest.objects.filter(
        resulting_event=event, venue=event.venue, status=BookingRequest.Status.ACCEPTED).exists()


def _pages_to_announce(event, new_slots):
    """The public pages behind an event whose followers haven't heard of it."""
    pages = []
    if event.followers_told_at is None:
        pages += [event.organizing_creator, event.organizing_venue]
        if event.venue and _venue_agreed(event):
            pages.append(event.venue)
    pages += [slot.creator for slot in new_slots]
    return [page for page in dict.fromkeys(pages) if page and page.publish_status == "published"]


def _followers(page, event):
    """Who to tell, apart from people who know already or are blocked either way."""
    return _reachable().filter(
        pk__in=page.followers.values("pk"), new_event_notices=True,
    ).exclude(user=event.created_by).exclude(
        blocked_users=event.created_by
    ).exclude(
        user__in=event.created_by.profile.blocked_users.values("pk")
    ).exclude(
        user__in=event.rsvps.values("user")
    ).exclude(
        user__in=Notification.objects.filter(
            notification_type=NEW_EVENT, url=event.get_absolute_url()).values("recipient")
    ).values_list("user_id", flat=True)


@transaction.atomic
def tell_followers():
    """Tell followers about new events, in one notice each. Returns how many people were told."""
    now = timezone.now()
    new_slots = EventSlot.objects.filter(
        status=EventSlot.Status.CONFIRMED, creator__isnull=False, followers_told_at=None,
    ).select_related("creator")
    events = Event.objects.filter(
        Q(followers_told_at=None) | Q(pk__in=new_slots.values("event")),
        is_published=True, status=Event.Status.SCHEDULED, start_datetime__gt=now,
    ).select_related("created_by__profile", "venue", "organizing_creator", "organizing_venue")

    news = defaultdict(list)  # user id: [(event, page), ...]
    for event in events:
        slots = list(new_slots.filter(event=event))
        told = set()
        for page in _pages_to_announce(event, slots):
            for user_id in _followers(page, event):
                if user_id not in told:
                    told.add(user_id)
                    news[user_id].append((event, page))
        # update(), so that this isn't recorded as an edit
        Event.objects.filter(pk=event.pk, followers_told_at=None).update(followers_told_at=now)
        EventSlot.objects.filter(pk__in=[slot.pk for slot in slots]).update(followers_told_at=now)

    notices = []
    for user_id, found in news.items():
        today = Notification.objects.filter(
            recipient=user_id, notification_type=NEW_EVENT, created_at__gt=now - timedelta(days=1))
        if today.count() >= DAILY_NEW_EVENT_NOTICES:
            continue  # still in My Plans and the weekly digest
        event, page = found[0]
        if len(found) == 1:
            message, url = f"{Truncator(page).chars(80)} has a new event: {_dated(event)}", event.get_absolute_url()
        else:
            names = ", ".join(_dated(event) for event, page in found[:2])
            more = f" and {len(found) - 2} more" if len(found) > 2 else ""
            message = f"{len(found)} new events from people and places you follow: {names}{more}"
            url = reverse("my_plans")
        notices.append(Notification(
            recipient_id=user_id, notification_type=NEW_EVENT, message=message[:500], url=url))
    Notification.objects.bulk_create(notices)
    return len(notices)


def send_reminders(now=None):
    """
    Remind people of the events they answered that start tomorrow, in one email
    and one notification. Returns how many people were reminded.
    """
    now = timezone.localtime(now)
    if now.hour not in REMINDER_HOURS:
        return 0
    today, tomorrow, after = (
        timezone.make_aware(datetime.combine(now.date() + timedelta(days=days), time.min)) for days in range(3)
    )
    answers = EventRSVP.objects.filter(
        event__is_published=True, event__status=Event.Status.SCHEDULED,
        event__start_datetime__gte=tomorrow, event__start_datetime__lt=after,
        created_at__lt=today,  # whoever answered today hasn't forgotten
        user__in=_reachable().filter(event_reminders=True).values("user"),
    ).exclude(
        user__in=Notification.objects.filter(
            notification_type=REMINDER, created_at__gte=today).values("recipient")
    ).exclude(user=F("event__created_by")).select_related(
        "user__profile", "event__venue").order_by("event__start_datetime")

    plans = defaultdict(list)
    for answer in answers:
        plans[answer.user].append(answer)
    for user, theirs in plans.items():
        first = theirs[0].event
        # Recorded first: if this is cut short, the next run must not send it twice.
        Notification.objects.create(
            recipient=user, notification_type=REMINDER,
            message=(
                f"Tomorrow: {_dated(first)}" if len(theirs) == 1
                else f"Tomorrow: {_dated(first)} and {len(theirs) - 1} more"
            )[:500],
            url=first.get_absolute_url() if len(theirs) == 1 else reverse("my_plans"),
        )
        if user.email:
            _mail_reminder(user, theirs)
    return len(plans)


def _mail_reminder(user, answers):
    lines = []
    for answer in answers:
        event = answer.event
        when = date_format(timezone.localtime(event.start_datetime), "l, F j, g:i A")
        place = f" at {event.location_display}" if event.location_display else ""
        lines.append(
            f"- {' '.join(event.title.split())}\n  {when}{place}\n"
            f"  You said: {answer.get_status_display()}\n  {site_url(event.get_absolute_url())}"
        )
    title = " ".join(answers[0].event.title.split())
    send_site_mail(
        subject=f"Tomorrow: {title}" if len(answers) == 1 else f"Tomorrow: {len(answers)} events in your plans",
        message=(
            f"Hi {user.profile.get_display_name()},\n\n"
            "You have plans for tomorrow.\n\n" + "\n\n".join(lines) +
            "\n\nCheck the event page before you go, in case something changed.\n\n"
            f"To stop these reminders, change your preferences:\n{site_url(reverse('preferences'))}"
        ),
        to=[user.email],
        signed=True,
    )
