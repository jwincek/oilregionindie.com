"""What a fan comes back for: the events they said they'd go to, and who they follow."""

from django.contrib.auth.decorators import login_required
from django.db.models import Q
from django.shortcuts import render
from django.utils import timezone
from django.views.decorators.http import require_GET

from apps.core.paging import paginate
from apps.creators.models import CreatorProfile
from apps.events.models import Event, EventRSVP, EventSlot
from apps.venues.models import VenueProfile


@login_required
@require_GET
def my_plans(request):
    coming = Event.objects.filter(Event.not_over(), is_published=True).select_related("venue", "created_by", "series")
    plans = paginate(request, coming.filter(rsvps__user=request.user))
    status = dict(EventRSVP.objects.filter(user=request.user, event__in=list(plans)).values_list("event", "status"))
    for event in plans:
        event.rsvp_label = EventRSVP.Status(status[event.pk]).label
    profile = request.user.profile
    playing = EventSlot.objects.filter(
        creator__in=profile.followed_creators.filter(publish_status="published"), status=EventSlot.Status.CONFIRMED)
    suggested = coming.exclude(rsvps__user=request.user).exclude(status=Event.Status.CANCELLED).filter(
        Q(venue__in=profile.followed_venues.filter(publish_status="published")) | Q(pk__in=playing.values("event"))
    ).filter(start_datetime__gte=timezone.now())[:5]
    return render(request, "hub/my_plans.html", {
        "plans": plans,
        "suggested": suggested,
        "following_count": _followed(profile.followed_creators).count() + _followed(profile.followed_venues).count(),
    })


def _followed(pages):
    return pages.filter(publish_status="published")


@login_required
@require_GET
def following(request):
    """Every creator and venue page the user follows, by name."""
    profile = request.user.profile
    names = [
        *((name.casefold(), pk, CreatorProfile) for pk, name in
          _followed(profile.followed_creators).values_list("pk", "display_name")),
        *((name.casefold(), pk, VenueProfile) for pk, name in
          _followed(profile.followed_venues).values_list("pk", "name")),
    ]
    page = paginate(request, sorted(names, key=lambda row: row[:2]), per_page=30)
    found = {}
    for model in (CreatorProfile, VenueProfile):
        found.update(model.objects.in_bulk([pk for name, pk, kind in page if kind is model]))
    rows = [
        {"page": found[pk], "kind": "creator" if model is CreatorProfile else "venue"}
        for name, pk, model in page if pk in found
    ]
    return render(request, "hub/following.html", {"page": page, "rows": rows})
