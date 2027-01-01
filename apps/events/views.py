from datetime import timedelta

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Q
from django.http import Http404, HttpResponse, HttpResponseForbidden
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.formats import date_format
from django.views.decorators.http import require_GET, require_POST

from apps.core.blocks import is_blocked_between
from apps.core.forms import first_error
from apps.core.inline_forms import render_inline_form
from apps.core.models import Notification
from apps.core.paging import paginate
from apps.core.rich_text import text_contains
from apps.core.search import search_or_contains
from apps.core.throttle import effective_limit, notify_once, too_many_attempts, too_many_recent

from . import duplication
from .forms import (
    BookingFeedbackForm, BookingRequestForm, BookingResponseForm,
    EndorsementForm, EventForm, EventSlotForm,
)
from .models import (
    BookingFeedback, BookingRequest, Endorsement, Event, EventRSVP, EventSlot,
    EventView,
)
from .notifications import (
    notify_booking_status_changed, notify_event_deleted, notify_event_relocated,
    notify_event_rescheduled, notify_event_status_changed, notify_lineup_change,
    notify_removed_by_venue, notify_slot_answered,
)
from .friends_going import who_is_going
from .periods import PERIODS, happening_in
from .publishing import Publication


@require_GET
def listing(request):
    """Upcoming events listing with filtering."""
    events = Event.objects.filter(
        Event.not_over(),
        is_published=True,
    ).select_related("venue", "created_by")

    event_type = request.GET.get("type")
    if event_type:
        events = events.filter(event_type=event_type)

    location = request.GET.get("location")
    if location:
        events = events.filter(
            Q(venue__city__icontains=location) | Q(venue__state__icontains=location)
            | Q(location_name__icontains=location)
            | Q(location_address__city__icontains=location)
            | Q(location_address__state__icontains=location)
        )

    venue_slug = request.GET.get("venue")
    if venue_slug:
        events = events.filter(venue__slug=venue_slug)

    cost = request.GET.get("cost")
    if cost == "free":
        events = events.filter(is_free=True)
    elif cost == "paid":
        events = events.filter(is_free=False)

    when = request.GET.get("when")
    if when not in PERIODS:
        when = ""
    if when:
        events = events.filter(happening_in(when))

    query = request.GET.get("q")
    if query:
        events = search_or_contains(
            events, query, Q(title__icontains=query) | text_contains("description", query))

    from apps.venues.models import VenueProfile
    venues = VenueProfile.objects.filter(publish_status="published").order_by("name")

    template = "events/_event_list.html" if request.htmx else "events/listing.html"

    return render(request, template, {
        "events": paginate(request, events),
        "event_types": Event.EventType.choices,
        "venues": venues,
        "current_type": event_type,
        "current_location": location or "",
        "current_venue": venue_slug or "",
        "current_cost": cost or "",
        "periods": PERIODS.items(),
        "current_when": when,
        "current_when_label": PERIODS.get(when, ""),
        "query": query or "",
    })


@require_GET
def detail(request, slug):
    """Event detail page with lineup."""
    event = get_object_or_404(
        Event.objects.select_related(
            "venue", "created_by", "organizing_creator", "organizing_venue"
        ).prefetch_related(
            "slots__creator__disciplines"
        ),
        slug=slug,
    )
    can_edit = request.user.is_authenticated and event.can_be_edited_by(request.user)
    if not event.can_be_viewed_by(request.user):
        raise Http404
    # Track the view — don't count the organizer viewing their own event.
    if event.is_published and (
        not request.user.is_authenticated or request.user != event.created_by
    ):
        EventView.record_view(event)
    return render(request, "events/detail.html", {
        "event": event,
        "can_edit": can_edit,
        "my_slots": event.slots_for(request.user) if request.user.is_authenticated else [],
        "can_remove_from_venue": (
            not can_edit and event.venue and event.venue.can_be_edited_by(request.user)
        ),
        **_rsvp_context(event, request.user),
    })


def _rsvp_context(event, user):
    """Public RSVP counts for an event, plus the viewer's own RSVP status."""
    rsvps = list(event.rsvps.all())
    my_rsvp = None
    if user.is_authenticated:
        my_rsvp = next((r.status for r in rsvps if r.user_id == user.pk), None)
    return {
        "going_count": sum(1 for r in rsvps if r.status == EventRSVP.Status.GOING),
        "interested_count": sum(
            1 for r in rsvps if r.status == EventRSVP.Status.INTERESTED
        ),
        "my_rsvp": my_rsvp,
        "friends_going": who_is_going(user, [event])[event.pk],
    }


@login_required
@require_POST
def rsvp(request, slug):
    """Toggle the current user's RSVP to an event. Clicking the status you
    already hold clears it; a different status switches to it."""
    event = get_object_or_404(Event, slug=slug, is_published=True)
    status = request.POST.get("status")
    if status not in (EventRSVP.Status.GOING, EventRSVP.Status.INTERESTED):
        raise Http404

    existing = EventRSVP.objects.filter(event=event, user=request.user).first()
    if existing and existing.status == status:
        existing.delete()
    else:
        EventRSVP.objects.update_or_create(
            event=event, user=request.user, defaults={"status": status}
        )

    if request.htmx:
        return render(
            request, "events/_rsvp_button.html",
            {"event": event, **_rsvp_context(event, request.user)},
        )
    return redirect(event.get_absolute_url())


@require_GET
def event_ics(request, slug):
    """Download a single event as an .ics calendar file (issue #22)."""
    event = get_object_or_404(Event, slug=slug, is_published=True)
    base = request.build_absolute_uri("/").rstrip("/")
    resp = HttpResponse(event.to_ics(base), content_type="text/calendar; charset=utf-8")
    resp["Content-Disposition"] = f'attachment; filename="{event.slug}.ics"'
    return resp


@require_GET
def calendar_view(request):
    """Monthly calendar view of events."""
    import calendar
    from datetime import date

    # Get year/month from query params, default to current
    today = timezone.localdate()
    try:
        year = int(request.GET.get("year", today.year))
        month = int(request.GET.get("month", today.month))
    except (ValueError, TypeError):
        year, month = today.year, today.month

    # Clamp to reasonable range
    if year < 2020 or year > today.year + 5:
        year = today.year
    month = max(1, min(12, month))

    # Get events for this month
    first_day = date(year, month, 1)
    if month == 12:
        last_day = date(year + 1, 1, 1)
    else:
        last_day = date(year, month + 1, 1)

    events = Event.objects.filter(
        is_published=True,
        start_datetime__date__gte=first_day,
        start_datetime__date__lt=last_day,
    ).select_related("venue").order_by("start_datetime")

    # Group events by day
    events_by_day = {}
    for event in events:
        day = timezone.localtime(event.start_datetime).day
        events_by_day.setdefault(day, []).append(event)

    # Build calendar grid
    cal = calendar.Calendar(firstweekday=6)  # Sunday first
    weeks = cal.monthdayscalendar(year, month)

    calendar_weeks = []
    for week in weeks:
        week_data = []
        for day in week:
            if day == 0:
                week_data.append({"day": 0, "events": [], "is_today": False})
            else:
                week_data.append({
                    "day": day,
                    "events": events_by_day.get(day, []),
                    "is_today": (day == today.day and month == today.month and year == today.year),
                })
        calendar_weeks.append(week_data)

    # Previous/next month navigation
    if month == 1:
        prev_year, prev_month = year - 1, 12
    else:
        prev_year, prev_month = year, month - 1
    if month == 12:
        next_year, next_month = year + 1, 1
    else:
        next_year, next_month = year, month + 1

    month_name = calendar.month_name[month]

    return render(request, "events/calendar.html", {
        "calendar_weeks": calendar_weeks,
        "month_name": month_name,
        "year": year,
        "month": month,
        "prev_year": prev_year,
        "prev_month": prev_month,
        "next_year": next_year,
        "next_month": next_month,
        "today": today,
        "total_events": events.count(),
    })


@require_GET
def past(request):
    """Archive of past events."""
    events = Event.objects.filter(
        ~Event.not_over(),
        is_published=True,
    ).select_related("venue", "created_by").order_by("-start_datetime")

    return render(request, "events/past.html", {"events": paginate(request, events)})


@login_required
@require_GET
def my_events(request):
    """The user's own events: drafts, upcoming, and past."""
    now = timezone.now()
    events = Event.editable_by(request.user).select_related("venue")
    published = events.filter(is_published=True)
    not_over = Event.not_over(now)
    past_events = published.exclude(not_over).order_by("-start_datetime")
    return render(request, "events/my_events.html", {
        "drafts": events.filter(is_published=False),
        "slot_requests": EventSlot.objects.filter(
            EventSlot.performed_by(request.user),
            status=EventSlot.Status.PENDING,
            event__start_datetime__gte=now,
            event__hidden_by_suspension=False,
        ).select_related("event__venue", "creator").order_by("event__start_datetime").distinct(),
        "upcoming": published.filter(not_over),
        "past_page": Paginator(past_events, 20).get_page(request.GET.get("page")),
    })


EVENT_LIMIT_MESSAGE = "You've created a lot of events recently. Please wait a bit before adding more."


def _too_many_events(user):
    """One hourly allowance, shared by creating and duplicating."""
    return too_many_recent(
        Event, timedelta(hours=1), effective_limit(user, 30, 10), created_by=user,
    )


def _say_if_waiting(request, event):
    if event.awaiting_review:
        messages.info(
            request,
            "Thanks! We check the first event from each new account, so this one "
            "will be public once we approve it.",
        )


def _warn_about_dates(request, event):
    """Any date is allowed, but a wrong year hides an event or lists it for years."""
    def day(moment):
        return date_format(timezone.localtime(moment), "F j, Y")

    start, end = event.start_datetime, event.end_datetime
    if event.is_over:
        warning = (
            f"This event's start date, {day(start)}, has passed, so it won't be listed "
            "with upcoming events.")
    elif start > timezone.now() + timedelta(days=730):
        warning = f"This event starts on {day(start)}, more than two years from now."
    elif end and end - start > timedelta(days=366):
        warning = f"This event runs for more than a year, and will be listed until {day(end)}."
    else:
        return
    messages.warning(request, f"{warning} If that's a mistake, edit the event.")


@login_required
def create(request):
    """Create a new event."""
    if request.method == "POST":
        form = EventForm(request.POST, request.FILES, user=request.user, choose_organizer=True)
        if form.is_valid() and _too_many_events(request.user):
            form.add_error(None, EVENT_LIMIT_MESSAGE)
        elif form.is_valid():
            event = form.save(commit=False)
            event.created_by = request.user
            event.organizing_creator = form.organizing_creator
            # Auto-set organizing_venue if event has a venue the user manages
            if event.venue and event.venue.can_be_edited_by(request.user):
                event.organizing_venue = event.venue
            publication = Publication(request.user)
            publication.prepare(event)
            event.save()
            form.save_m2m()
            publication.announce(event)
            _say_if_waiting(request, event)
            _warn_about_dates(request, event)
            return redirect("events:detail", slug=event.slug)
    else:
        # Smart defaults
        initial = {}
        user_venues = list(request.user.venue_profiles.all())
        if user_venues:
            initial["venue"] = user_venues[0]
        form = EventForm(initial=initial, user=request.user, choose_organizer=True)

    return render(request, "events/create.html", {"form": form})


@login_required
def edit(request, slug):
    """Edit an event (organizer or manager only)."""
    event = get_object_or_404(Event, slug=slug)
    if not event.can_be_edited_by(request.user):
        from django.http import HttpResponseForbidden
        return HttpResponseForbidden()

    old_status = event.status
    old_start = event.start_datetime
    old_location = event.location_display
    old_venue = event.venue
    choose_organizer = event.can_change_organizer(request.user)
    publication = Publication(request.user, event)
    if request.method == "POST":
        form = EventForm(request.POST, request.FILES, instance=event, user=request.user,
                         choose_organizer=choose_organizer)
        if form.is_valid():
            event = form.save(commit=False)
            if choose_organizer:
                event.organizing_creator = form.organizing_creator
            _correct_organizing_venue(event, old_venue, request.user)
            publication.prepare(event)
            event.save()
            form.save_m2m()
            publication.announce(event)
            _say_if_waiting(request, event)
            if event.start_datetime != old_start:
                _warn_about_dates(request, event)
            audience = {"followers": publication.was_public, "actor": request.user}
            # Tell followers of the organizing profiles when a show they
            # might attend gets cancelled or postponed (issue #20).
            if event.status != old_status and event.status in (
                Event.Status.CANCELLED, Event.Status.POSTPONED,
            ):
                notify_event_status_changed(event, **audience)
            # ... or gets a new date or time.
            notify_event_rescheduled(event, old_start, **audience)
            # ... or moves somewhere else (issue #44). Snapshot where it
            # was so the listing can say "moved from X".
            new_location = event.location_display
            if old_location and new_location and new_location != old_location:
                event.previous_location = old_location
                event.save(update_fields=["previous_location"])
                notify_event_relocated(event, old_location, **audience)
            elif new_location and not old_location and event.removed_by_venue:
                # People were told it left the venue; now say where it went.
                notify_event_relocated(event, event.removed_by_venue.name, **audience)
            return redirect("events:detail", slug=event.slug)
    else:
        form = EventForm(instance=event, user=request.user, choose_organizer=choose_organizer)

    return render(request, "events/edit.html", {
        "form": form,
        "event": event,
        "can_delete": event.can_be_deleted_by(request.user),
    })


def _correct_organizing_venue(event, old_venue, user):
    """
    Someone who picks the wrong one of their venues and then corrects it means
    the right one to be the organizer too. Moving a show to someone else's
    venue leaves their own as the organizer.
    """
    if event.venue == old_venue or not event.venue or not event.venue.can_be_edited_by(user):
        return
    organizer = event.organizing_venue
    if organizer is None or (organizer == old_venue and organizer.can_be_edited_by(user)):
        event.organizing_venue = event.venue


@login_required
def delete(request, slug):
    """Delete an event for good, after a page that says what goes with it."""
    event = get_object_or_404(Event, slug=slug)
    if not event.can_be_deleted_by(request.user):
        return HttpResponseForbidden()

    if request.method == "POST":
        # The limit on new events counts only those that still exist.
        if too_many_attempts("event-delete", request.user.pk, limit=30, seconds=3600):
            messages.error(request, "You've deleted a lot of events recently. Please wait a bit.")
            return redirect("events:edit", slug=event.slug)
        with transaction.atomic():
            notify_event_deleted(event, request.user)
            event.delete()
        messages.success(request, f'"{event.title}" was deleted.')
        return redirect("events:my_events")

    return render(request, "events/delete.html", {
        "event": event,
        "rsvp_count": event.rsvps.exclude(user=request.user).count(),
        "still_on": not event.is_over and event.status != Event.Status.CANCELLED,
    })


@login_required
def duplicate(request, slug):
    """Create a new event from an existing one (issue #21)."""
    source, err = _get_editable_event(request, slug)
    if err:
        return err

    form = EventForm(
        request.POST or None, request.FILES or None,
        initial=duplication.initial_data(source), user=request.user,
    )
    if request.method == "POST" and form.is_valid():
        if _too_many_events(request.user):
            form.add_error(None, EVENT_LIMIT_MESSAGE)
        else:
            with transaction.atomic():
                event = form.save(commit=False)
                event.created_by = request.user
                duplication.set_organizers(event, source, request.user)
                publication = Publication(request.user)
                publication.prepare(event)
                event.save()
                form.save_m2m()
                duplication.copy_map_pin(event, source)
                if request.POST.get("copy_lineup"):
                    duplication.copy_lineup(event, source, request.user)
            publication.announce(event)
            _say_if_waiting(request, event)
            _warn_about_dates(request, event)
            messages.success(request, f'"{event.title}" created.')
            return redirect("events:detail", slug=event.slug)

    return render(request, "events/create.html", {
        "form": form,
        "source": source,
        "copy_lineup": bool(request.POST.get("copy_lineup")),
    })


# ---------------------------------------------------------------------------
# Lineup management (HTMX-powered)
# ---------------------------------------------------------------------------


def _get_editable_event(request, slug):
    """Get an event the current user can edit, or 403."""
    event = get_object_or_404(Event, slug=slug)
    if not event.can_be_edited_by(request.user):
        return None, HttpResponseForbidden()
    return event, None


def _lineup_context(event):
    return {
        "event": event,
        "slots": event.all_slots,
    }


@login_required
def lineup(request, slug):
    """List lineup slots for an event (HTMX partial)."""
    event, err = _get_editable_event(request, slug)
    if err:
        return err
    return render(request, "events/_lineup.html", _lineup_context(event))


@login_required
def add_slot(request, slug):
    """Add a slot to an event's lineup via HTMX."""
    event, err = _get_editable_event(request, slug)
    if err:
        return err

    if request.method == "POST":
        form = EventSlotForm(request.POST, event=event, user=request.user)
        if form.is_valid():
            slot = form.save(commit=False)
            slot.event = event
            slot.save()
            notify_lineup_change(slot, "added", actor=request.user)
            return render(request, "events/_lineup.html", _lineup_context(event))
    else:
        # Default sort_order to next in sequence
        next_order = (event.slots.count()) * 1
        form = EventSlotForm(event=event, initial={"sort_order": next_order})

    return render_inline_form(request, "events/_slot_form.html", {
        "form": form,
        "event": event,
    })


@login_required
def edit_slot(request, slug, pk):
    """Edit a lineup slot via HTMX."""
    event, err = _get_editable_event(request, slug)
    if err:
        return err
    slot = get_object_or_404(EventSlot, pk=pk, event=event)
    old_slot_status = slot.status
    old_creator = slot.creator

    if request.method == "POST":
        form = EventSlotForm(request.POST, instance=slot, event=event, user=request.user)
        if form.is_valid():
            form.save()
            if (
                slot.status == EventSlot.Status.CANCELLED
                and old_slot_status != EventSlot.Status.CANCELLED
            ):
                notify_lineup_change(slot, "cancelled", actor=request.user)
            elif slot.creator != old_creator:
                notify_lineup_change(
                    EventSlot(event=event, creator=old_creator), "removed", actor=request.user)
                notify_lineup_change(slot, "added", actor=request.user)
            elif (
                old_slot_status == EventSlot.Status.CANCELLED
                and slot.status != EventSlot.Status.CANCELLED
            ):
                notify_lineup_change(slot, "added", actor=request.user)
            return render(request, "events/_lineup.html", _lineup_context(event))
    else:
        form = EventSlotForm(instance=slot, event=event)

    return render_inline_form(request, "events/_slot_form.html", {
        "form": form,
        "event": event,
        "slot": slot,
    })


@login_required
@require_POST
def delete_slot(request, slug, pk):
    """Remove a slot from an event's lineup via HTMX."""
    event, err = _get_editable_event(request, slug)
    if err:
        return err
    slot = get_object_or_404(EventSlot, pk=pk, event=event)
    notify_lineup_change(slot, "removed", actor=request.user)
    slot.delete()
    return render(request, "events/_lineup.html", _lineup_context(event))


@login_required
@require_POST
def answer_slot(request, slug, pk):
    """A performer confirms their slot, or takes themselves off the lineup."""
    event = get_object_or_404(Event, slug=slug)
    if not event.can_be_viewed_by(request.user):
        raise Http404
    slot = get_object_or_404(event.slots_for(request.user), pk=pk)

    if request.POST.get("answer") == "confirm":
        if slot.status == EventSlot.Status.PENDING:
            slot.status = EventSlot.Status.CONFIRMED
            slot.save(update_fields=["status"])
            notify_slot_answered(slot, True, request.user)
        messages.success(request, f'You\'re confirmed for "{event.title}".')
    elif request.POST.get("answer") == "remove":
        notify_slot_answered(slot, False, request.user)
        slot.delete()
        messages.success(request, f'You\'re off the lineup for "{event.title}".')
    else:
        raise Http404

    if event.can_be_viewed_by(request.user):
        return redirect("events:detail", slug=event.slug)
    return redirect("events:my_events")


@login_required
@require_POST
def remove_from_venue(request, slug):
    """
    A venue takes someone else's event off its page. The event stays up without
    a place, and can't be listed at that venue again.
    """
    event = get_object_or_404(Event.objects.select_related("venue"), slug=slug, is_published=True)
    venue = event.venue
    if not venue or not venue.can_be_edited_by(request.user):
        return HttpResponseForbidden()

    with transaction.atomic():
        event.venue = None
        event.removed_by_venue = venue
        event.save()
        event.slots.filter(venue_area__venue=venue).update(venue_area=None)
        if not event.is_over:
            notify_removed_by_venue(event, venue)
    messages.success(request, f'"{event.title}" is no longer listed at {venue.name}.')
    return redirect(venue.get_absolute_url())


# ---------------------------------------------------------------------------
# Booking requests
# ---------------------------------------------------------------------------


def _may_send_from(pages):
    """Leave out pages that the hub has hidden."""
    return [page for page in pages if not page.is_suppressed]


def _sending_page(request, pages, field):
    """The page chosen in the form or the link, or else the first one."""
    # The form first: its own address can still hold the link's choice.
    slug = request.POST.get(field) or request.GET.get(field)
    return next((page for page in pages if page.slug == slug), pages[0])


@login_required
def booking_inbox(request):
    """Show all booking requests for the pages the user owns or manages."""
    from apps.creators.models import CreatorProfile
    from apps.venues.models import VenueProfile

    creators = list(CreatorProfile.run_by(request.user))
    venues = list(VenueProfile.run_by(request.user))

    # Build query for all requests involving the user's profiles
    filters = Q()
    if creators:
        filters |= Q(creator__in=creators)
    if venues:
        filters |= Q(venue__in=venues)

    if not filters:
        requests_list = BookingRequest.objects.none()
    else:
        requests_list = BookingRequest.objects.filter(filters).select_related(
            "creator", "venue", "initiated_by"
        ).distinct()

    # Apply search filter
    query = request.GET.get("q", "").strip()
    if query:
        requests_list = requests_list.filter(
            Q(creator__display_name__icontains=query) |
            Q(venue__name__icontains=query) |
            Q(message__icontains=query)
        )

    # Apply status filter
    status_filter = request.GET.get("status", "")
    if status_filter:
        requests_list = requests_list.filter(status=status_filter)

    # Split into actionable (pending, received) and other
    received_pending = [r for r in requests_list if r.status == "pending" and r.can_be_responded_to_by(request.user)]
    sent_pending = [r for r in requests_list if r.status == "pending" and not r.can_be_responded_to_by(request.user)]
    resolved = [r for r in requests_list if r.status != "pending"]

    return render(request, "events/booking_inbox.html", {
        "received_pending": received_pending,
        "sent_pending": sent_pending,
        "resolved": resolved,
        "query": query,
        "status_filter": status_filter,
        "total_count": len(received_pending) + len(sent_pending) + len(resolved),
    })


@login_required
def booking_detail(request, pk):
    """View a booking request and optionally respond."""
    booking = get_object_or_404(
        BookingRequest.objects.select_related("creator", "venue", "initiated_by"),
        pk=pk,
    )

    if not booking.can_be_viewed_by(request.user):
        raise Http404

    can_respond = booking.status == "pending" and booking.can_be_responded_to_by(request.user)
    response_form = BookingResponseForm() if can_respond else None

    # Feedback: only for accepted bookings, check if user already left feedback
    my_feedback = booking.feedback.filter(author=request.user).first()
    other_feedback = booking.feedback_for(request.user)
    can_leave_feedback = (
        booking.status == "accepted"
        and booking.can_be_viewed_by(request.user)
        and not my_feedback
    )
    feedback_form = BookingFeedbackForm() if can_leave_feedback else None

    return render(request, "events/booking_detail.html", {
        "booking": booking,
        "can_respond": can_respond,
        "response_form": response_form,
        "my_feedback": my_feedback,
        "other_feedback": other_feedback,
        "can_leave_feedback": can_leave_feedback,
        "feedback_form": feedback_form,
    })


@login_required
@require_POST
def booking_respond(request, pk):
    """Accept or decline a booking request."""
    booking = get_object_or_404(BookingRequest, pk=pk)

    if booking.status != "pending" or not booking.can_be_responded_to_by(request.user):
        return HttpResponseForbidden()

    form = BookingResponseForm(request.POST)
    if form.is_valid():
        action = form.cleaned_data["action"]
        booking.response_message = form.cleaned_data.get("response_message", "")
        booking.responded_at = timezone.now()

        if action == "accept":
            booking.status = BookingRequest.Status.ACCEPTED
            messages.success(request, "Booking request accepted.")
        else:
            booking.status = BookingRequest.Status.DECLINED
            messages.info(request, "Booking request declined.")

        booking.save(update_fields=["status", "response_message", "responded_at", "updated_at"])
        notify_booking_status_changed(booking)
    else:
        messages.error(request, f"Your answer wasn't saved. {first_error(form)}")

    return redirect("events:booking_detail", pk=booking.pk)


@login_required
@require_POST
def booking_withdraw(request, pk):
    """Withdraw a pending booking request (initiator only)."""
    booking = get_object_or_404(BookingRequest, pk=pk)

    if booking.status != "pending" or booking.initiated_by != request.user:
        return HttpResponseForbidden()

    booking.status = BookingRequest.Status.WITHDRAWN
    booking.save(update_fields=["status", "updated_at"])
    messages.info(request, "Booking request withdrawn.")

    return redirect("events:booking_inbox")


HIDDEN_PROFILE_MESSAGE = "Your profile is hidden, so it can't send booking requests."


@login_required
def booking_create(request, direction, profile_slug):
    """
    Create a booking request.
    direction: 'to-venue' (creator initiates) or 'to-creator' (venue initiates)
    profile_slug: the target profile's slug
    """
    from apps.creators.models import CreatorProfile
    from apps.venues.models import VenueProfile

    if direction == "to-venue":
        # Creator is requesting to book at a venue
        # user__isnull=False: unclaimed (admin-seeded) listings have no one
        # behind them to answer, and the notification path needs a recipient
        venue = get_object_or_404(
            VenueProfile, slug=profile_slug, publish_status="published",
            user__isnull=False,
        )
        # The user's own profile first. Someone has to be there for the answer.
        user_creators = sorted(
            CreatorProfile.run_by(request.user).filter(user__isnull=False).select_related("user"),
            key=lambda c: (c.user_id != request.user.pk, c.display_name),
        )
        if not user_creators:
            messages.error(request, "You need a creator profile to send booking requests.")
            return redirect("creators:setup")
        user_creators = _may_send_from(user_creators)
        if not user_creators:
            messages.error(request, HIDDEN_PROFILE_MESSAGE)
            return redirect("events:booking_inbox")
        creator = _sending_page(request, user_creators, "from_creator")
        target_name = venue.name
        booking_direction = BookingRequest.Direction.CREATOR_TO_VENUE
    elif direction == "to-creator":
        # Venue is inviting a creator
        creator = get_object_or_404(
            CreatorProfile, slug=profile_slug, publish_status="published",
            user__isnull=False,
        )
        # Find which venues the user manages
        user_venues = list({v.pk: v for v in (
            list(request.user.venue_profiles.all()) +
            list(request.user.managed_venue_profiles.all())
        )}.values())
        if not user_venues:
            messages.error(request, "You need a venue profile to send booking invitations.")
            return redirect("venues:setup")
        user_venues = _may_send_from(user_venues)
        if not user_venues:
            messages.error(request, HIDDEN_PROFILE_MESSAGE)
            return redirect("events:booking_inbox")
        venue = _sending_page(request, user_venues, "from_venue")
        target_name = creator.display_name
        booking_direction = BookingRequest.Direction.VENUE_TO_CREATOR
    else:
        raise Http404

    target = venue if direction == "to-venue" else creator
    if not target.is_accepting_bookings:
        messages.info(request, f"{target_name} isn't accepting booking requests right now.")
        return redirect(target.get_absolute_url())

    if request.method == "POST":
        form = BookingRequestForm(request.POST)
        if form.is_valid():
            sender, target_owner = (
                (creator.user, venue.user)
                if booking_direction == BookingRequest.Direction.CREATOR_TO_VENUE
                else (venue.user, creator.user)
            )
            # A manager can't get around a block on the page's owner.
            if any(is_blocked_between(person, target_owner) for person in (request.user, sender)):
                messages.error(request, "You can't send a booking request to this account.")
                return redirect("events:booking_inbox")
            if too_many_recent(BookingRequest, timedelta(hours=1),
                               effective_limit(request.user, 10, 3),
                               initiated_by=request.user):
                messages.error(request, "You've sent a lot of booking requests recently. Please wait a bit before sending more.")
                return redirect("events:booking_inbox")
            booking = form.save(commit=False)
            booking.creator = creator
            booking.venue = venue
            booking.initiated_by = request.user
            booking.direction = booking_direction
            booking.save()
            notify_booking_status_changed(booking)
            messages.success(request, f"Booking request sent to {target_name}.")
            return redirect("events:booking_inbox")
    else:
        form = BookingRequestForm()

    return render(request, "events/booking_create.html", {
        "form": form,
        "direction": direction,
        "target_name": target_name,
        "creator": creator,
        "venue": venue,
        "user_venues": user_venues if direction == "to-creator" else [],
        "user_creators": user_creators if direction == "to-venue" else [],
    })


# ---------------------------------------------------------------------------
# Create event from accepted booking
# ---------------------------------------------------------------------------


@login_required
def create_from_booking(request, pk):
    """Pre-fill an event form from an accepted booking request."""
    booking = get_object_or_404(BookingRequest, pk=pk, status="accepted")

    if not booking.can_be_viewed_by(request.user):
        return HttpResponseForbidden()

    if is_blocked_between(booking.creator.user, booking.venue.user):
        messages.error(request, "You can't create an event from this booking.")
        return redirect("events:booking_detail", pk=booking.pk)

    from apps.creators.models import CreatorProfile

    if booking.resulting_event:
        messages.info(request, "An event has already been created from this booking.")
        return redirect("events:booking_detail", pk=booking.pk)

    if request.method == "POST":
        form = EventForm(request.POST, request.FILES, user=request.user)
        if form.is_valid():
            event = form.save(commit=False)
            event.created_by = request.user
            # As in any lineup, only the performer can say they're playing: the
            # title, date and place are new since they agreed to the booking.
            confirmed = booking.creator.can_be_edited_by(request.user)
            if confirmed:
                event.organizing_creator = booking.creator
            else:
                event.organizing_creator = CreatorProfile.main_for(request.user)
            if event.venue and event.venue.can_be_edited_by(request.user):
                event.organizing_venue = event.venue
            publication = Publication(request.user)
            publication.prepare(event)
            with transaction.atomic():
                event.save()
                form.save_m2m()
                slot = EventSlot.objects.create(
                    event=event,
                    creator=booking.creator,
                    status=EventSlot.Status.CONFIRMED if confirmed else EventSlot.Status.PENDING,
                )
                booking.resulting_event = event
                booking.save(update_fields=["resulting_event", "updated_at"])
            publication.announce(event)
            notify_lineup_change(slot, "added", actor=request.user)
            _say_if_waiting(request, event)
            _warn_about_dates(request, event)

            messages.success(request, f'Event "{event.title}" created from booking.')
            return redirect("events:detail", slug=event.slug)
    else:
        # Pre-fill the form from booking details
        form = EventForm(initial={
            "event_type": booking.event_type,
            "venue": booking.venue,
            "organizing_venue": booking.venue,
            "organizing_creator": booking.creator if booking.is_venue_initiated else None,
            "is_published": False,
        })

    return render(request, "events/create.html", {
        "form": form,
        "booking": booking,
    })


# ---------------------------------------------------------------------------
# Booking feedback (private)
# ---------------------------------------------------------------------------


@login_required
@require_POST
def booking_feedback(request, pk):
    """Leave private feedback on an accepted booking."""
    booking = get_object_or_404(BookingRequest, pk=pk, status="accepted")

    if not booking.can_be_viewed_by(request.user):
        return HttpResponseForbidden()

    # Check user hasn't already left feedback
    if booking.feedback.filter(author=request.user).exists():
        messages.info(request, "You've already left feedback for this booking.")
        return redirect("events:booking_detail", pk=booking.pk)

    form = BookingFeedbackForm(request.POST)
    if form.is_valid():
        fb = form.save(commit=False)
        fb.booking = booking
        fb.author = request.user
        fb.save()
        messages.success(request, "Feedback saved. Only the other party can see it.")
    else:
        messages.error(request, f"Your feedback wasn't saved. {first_error(form)}")

    return redirect("events:booking_detail", pk=booking.pk)


# ---------------------------------------------------------------------------
# Endorsements (public)
# ---------------------------------------------------------------------------


@login_required
def endorse(request, creator_slug, venue_slug):
    """Create an endorsement between a creator and venue."""
    from apps.creators.models import CreatorProfile
    from apps.venues.models import VenueProfile

    creator = get_object_or_404(CreatorProfile, slug=creator_slug, publish_status="published")
    venue = get_object_or_404(VenueProfile, slug=venue_slug, publish_status="published")

    # User must be the creator or the venue owner/manager
    is_creator_side = creator.can_be_edited_by(request.user)
    is_venue_side = venue.can_be_edited_by(request.user)
    if not is_creator_side and not is_venue_side:
        return HttpResponseForbidden()

    if any(is_blocked_between(a, b) for a, b in (
        (request.user, creator.user), (request.user, venue.user), (creator.user, venue.user),
    )):
        messages.error(request, "You can't endorse this profile.")
        return redirect(creator.get_absolute_url() if is_venue_side else venue.get_absolute_url())

    if is_creator_side and is_venue_side:
        messages.info(request, "You run both of these profiles, so you can't endorse one from the other.")
        return redirect(creator.get_absolute_url())

    # Check for existing endorsement from this user
    if Endorsement.objects.filter(creator=creator, venue=venue, author=request.user).exists():
        messages.info(request, "You've already endorsed this relationship.")
        return redirect(creator.get_absolute_url() if is_venue_side else venue.get_absolute_url())

    if request.method == "POST":
        form = EndorsementForm(request.POST)
        if form.is_valid():
            endorsement = form.save(commit=False)
            endorsement.creator = creator
            endorsement.venue = venue
            endorsement.author = request.user
            endorsement.save()

            # Notify the other party, unless their profile is unclaimed
            if is_creator_side and venue.user:
                notify_once(
                    recipient=venue.user,
                    actor=request.user,
                    notification_type=Notification.NotificationType.FOLLOW,
                    message=f"{creator.display_name} endorsed {venue.name}",
                    url=f"/venues/{venue.slug}/",
                )
            elif not is_creator_side and creator.user:
                notify_once(
                    recipient=creator.user,
                    actor=request.user,
                    notification_type=Notification.NotificationType.FOLLOW,
                    message=f"{venue.name} endorsed {creator.display_name}",
                    url=creator.get_absolute_url(),
                )

            messages.success(request, "Endorsement published.")
            return redirect(creator.get_absolute_url() if is_venue_side else venue.get_absolute_url())
    else:
        form = EndorsementForm()

    return render(request, "events/endorse.html", {
        "form": form,
        "creator": creator,
        "venue": venue,
        "is_creator_side": is_creator_side,
    })


@login_required
def edit_endorsement(request, pk):
    """Edit an endorsement (author only)."""
    endorsement = get_object_or_404(Endorsement, pk=pk, author=request.user)

    if request.method == "POST":
        form = EndorsementForm(request.POST, instance=endorsement)
        if form.is_valid():
            form.save()
            messages.success(request, "Endorsement updated.")
            return redirect(endorsement.creator.get_absolute_url())
    else:
        form = EndorsementForm(instance=endorsement)

    return render(request, "events/endorse.html", {
        "form": form,
        "creator": endorsement.creator,
        "venue": endorsement.venue,
        "is_creator_side": endorsement.is_from_creator,
        "editing": True,
    })


@login_required
@require_POST
def delete_endorsement(request, pk):
    """Delete an endorsement (author only)."""
    endorsement = get_object_or_404(Endorsement, pk=pk, author=request.user)
    creator_url = endorsement.creator.get_absolute_url()
    endorsement.delete()
    messages.info(request, "Endorsement removed.")
    return redirect(creator_url)


@require_GET
def series_detail(request, slug):
    """A festival / pop-up crawl page: all published events in a series."""
    from .models import EventSeries

    series = get_object_or_404(EventSeries, slug=slug)
    series_events = series.events.filter(is_published=True).select_related("venue")
    return render(request, "events/series_detail.html", {
        "series": series,
        "events": series_events,
    })
