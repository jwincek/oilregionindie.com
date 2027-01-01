"""What a fan comes back for: the events they said they'd go to, and who they follow."""

from django.contrib.auth.decorators import login_required
from django.db.models import Q
from django.http import Http404
from django.shortcuts import get_object_or_404, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET

from apps.core.friends import (
    are_friends, can_see_page, friend_code, friends_of, friends_sharing_plans, requests_from, requests_to,
)
from apps.core.models import UserProfile
from apps.core.paging import paginate
from apps.creators.models import CreatorProfile
from apps.events.friends_going import and_more, who_is_going
from apps.events.models import Event, EventRSVP, EventSlot
from apps.venues.models import VenueProfile

SHOWN = 30  # most followed pages of each kind listed on a fan page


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
    friends_going = list(coming.exclude(rsvps__user=request.user).exclude(status=Event.Status.CANCELLED).filter(
        pk__in=_going(friends_sharing_plans(request.user)).values("event"))[:5])
    going_by_event = who_is_going(request.user, friends_going)
    for event in friends_going:
        event.rsvp_label = f"{and_more(going_by_event[event.pk])} going"
    return render(request, "hub/my_plans.html", {
        "plans": plans,
        "friends_going": friends_going,
        "suggested": suggested,
        "following_count": _followed(profile.followed_creators).count() + _followed(profile.followed_venues).count(),
        "friend_requests": requests_to(request.user).count(),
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
    return render(request, "hub/following.html", {
        "page": page, "rows": rows, "friend_requests": requests_to(request.user).count()})


def _going(users):
    return EventRSVP.objects.filter(status=EventRSVP.Status.GOING, user__in=users)


@login_required
@never_cache
@require_GET
def friends(request):
    """A member's friends, requests to answer, and the link that adds more."""
    profile = request.user.profile
    waiting = list(requests_to(request.user)[:50])
    return render(request, "hub/friends.html", {
        "page": paginate(request, friends_of(request.user), per_page=30),
        "waiting": waiting,
        "friend_requests": len(waiting),
        "sent": requests_from(request.user)[:50],
        "friend_link": request.build_absolute_uri(reverse("add_friend", args=[friend_code(profile)])),
        "following_count": _followed(profile.followed_creators).count() + _followed(profile.followed_venues).count(),
    })


@login_required
@never_cache
@require_GET
def member_page(request, pk):
    """A fan's page. Members see it only if its owner turned it on; friends always do."""
    member = get_object_or_404(UserProfile.objects.select_related("user"), pk=pk)
    if request.user.profile.has_blocked(member.user):
        return render(request, "hub/member.html", {"member": member, "blocked": True})
    if not can_see_page(request.user, member):
        raise Http404
    own = member.user == request.user
    friend = not own and are_friends(request.user, member.user)
    events = []
    if own or (friend and member.shares_plans):
        events = Event.objects.filter(
            Event.not_over(), is_published=True, pk__in=_going([member.user]).values("event"),
        ).select_related("venue", "created_by", "series")[:10]
    return render(request, "hub/member.html", {
        "member": member, "own": own, "friend": friend, "events": events,
        "asked": requests_from(request.user).filter(to_user=member.user).exists(),
        "creators": _followed(member.followed_creators).order_by("display_name")[:SHOWN],
        "venues": _followed(member.followed_venues).order_by("name")[:SHOWN],
    })
