from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db.models import Q
from django.utils import timezone
from django.http import HttpResponseForbidden
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_GET, require_POST

from apps.core.facets import decorate_options, facet_counts
from apps.core.inline_forms import render_inline_form
from apps.core.models import AvailabilityType
from apps.core.notifications import notify_admin_profile_submitted
from apps.core.paging import paginate
from apps.core.profile_changes import watch_profile
from apps.core.rich_text import text_contains

from .forms import (
    FeaturedItemForm, VenueContactForm, VenueProfileForm, VenueSocialLinkForm,
    WhatsOnNowForm,
)
from .models import FeaturedItem, VenueContact, VenueProfile, VenueSocialLink


@require_GET
def directory(request):
    """Browsable venue directory."""
    from apps.venues.models import Amenity

    base = VenueProfile.objects.filter(
        publish_status="published"
    ).select_related("user").prefetch_related("availabilities__availability_type")

    venue_type = request.GET.get("type") or ""
    amenity = request.GET.get("amenity") or ""
    availability_slug = request.GET.get("availability") or ""
    location = request.GET.get("location") or ""

    def _apply_type(qs):
        return qs.filter(venue_type=venue_type) if venue_type else qs

    def _apply_amenity(qs):
        return qs.filter(amenities__slug=amenity) if amenity else qs

    def _apply_availability(qs):
        if not availability_slug:
            return qs
        return qs.filter(
            availabilities__availability_type__slug=availability_slug,
            availabilities__is_active=True,
        )

    def _apply_location(qs):
        if not location:
            return qs
        return qs.filter(
            Q(city__icontains=location) | Q(state__icontains=location)
        )

    appliers = {
        "type": _apply_type,
        "amenity": _apply_amenity,
        "availability": _apply_availability,
        "location": _apply_location,
    }

    def _filtered_except(skip):
        qs = base
        for name, fn in appliers.items():
            if name != skip:
                qs = fn(qs)
        return qs

    type_counts = facet_counts(_filtered_except("type"), "venue_type")
    amenity_counts = facet_counts(_filtered_except("amenity"), "amenities__slug")
    availability_counts = facet_counts(
        _filtered_except("availability"),
        "availabilities__availability_type__slug",
    )

    venues = base
    for fn in appliers.values():
        venues = fn(venues)

    query = request.GET.get("q")
    if query:
        venues = venues.distinct()
        from wagtail.search.backends import get_search_backend
        try:
            search_results = get_search_backend().search(query, venues)
            if search_results.count():
                venues = search_results
            else:
                venues = venues.filter(
                    Q(name__icontains=query) | text_contains("description", query)
                )
        except Exception:
            venues = venues.filter(
                Q(name__icontains=query) | text_contains("description", query)
            )
    else:
        venues = venues.distinct()

    type_options = decorate_options(
        list(VenueProfile.VenueType.choices), type_counts, venue_type,
    )
    amenity_options = decorate_options(
        Amenity.objects.all(), amenity_counts, amenity,
    )
    availability_options = decorate_options(
        AvailabilityType.for_venues(), availability_counts, availability_slug,
    )

    current_amenity_label = ""
    if amenity:
        a = Amenity.objects.filter(slug=amenity).first()
        if a:
            current_amenity_label = a.name

    template = "venues/_venue_list.html" if request.htmx else "venues/directory.html"

    return render(request, template, {
        "venues": paginate(request, venues, 24),
        "type_options": type_options,
        "amenity_options": amenity_options,
        "availability_options": availability_options,
        "current_type": venue_type,
        "current_amenity": amenity,
        "current_amenity_label": current_amenity_label,
        "current_availability": availability_slug,
        "current_location": location or "",
        "query": query or "",
    })


@require_GET
def detail(request, slug):
    """Individual venue profile page. Owners can preview unpublished profiles."""
    venue = get_object_or_404(
        VenueProfile.objects.prefetch_related(
            "events", "amenities", "social_links", "featured_items"),
        slug=slug,
    )

    # Only published profiles are visible to the public
    if not venue.is_published and not venue.can_be_edited_by(request.user):
        from django.http import Http404
        raise Http404

    # Track profile view (don't count owner viewing own profile)
    if venue.is_published and (not request.user.is_authenticated or request.user != venue.user):
        from apps.core.models import ProfileView
        ProfileView.record_view(venue=venue)

    is_following = (
        request.user.is_authenticated
        and hasattr(request.user, "profile")
        and request.user.profile.followed_venues.filter(pk=venue.pk).exists()
    )
    is_blocked = (
        request.user.is_authenticated
        and venue.user is not None
        and request.user != venue.user
        and request.user.profile.has_blocked(venue.user)
    )

    from apps.events.models import Endorsement, Event
    upcoming_events = Event.objects.filter(
        is_published=True,
        start_datetime__gte=timezone.now(),
        venue=venue,
    ).select_related("venue").prefetch_related(
        "slots__creator"
    ).order_by("start_datetime")[:10]

    # Unclaimed listings have no one behind them to answer a booking.
    is_accepting_bookings = venue.is_claimed and venue.availabilities.filter(
        availability_type__slug="accepting-booking-requests",
        is_active=True,
    ).exists()

    return render(request, "venues/detail.html", {
        "venue": venue,
        "is_preview": not venue.is_published,
        "is_following": is_following,
        "is_blocked": is_blocked,
        "can_edit": venue.can_be_edited_by(request.user),
        "upcoming_events": upcoming_events,
        "is_accepting_bookings": is_accepting_bookings,
        "endorsements": Endorsement.visible().filter(venue=venue),
    })


@login_required
def stats(request, slug):
    """
    Engagement dashboard for a venue owner (issue #85): venue profile
    views, event views, and RSVPs across the venue's events — the
    "the hub drove this crowd" attribution, per-event.
    """
    from datetime import timedelta
    from django.db.models import Count, Sum
    from apps.core.models import ProfileView
    from apps.events.models import Event, EventRSVP, EventView

    venue = get_object_or_404(VenueProfile, slug=slug)
    if not venue.can_be_edited_by(request.user):
        return HttpResponseForbidden()

    today = timezone.localdate()
    thirty_days_ago = today - timedelta(days=30)

    def _sum(qs):
        return qs.aggregate(t=Sum("count"))["t"] or 0

    profile_views_30d = _sum(ProfileView.objects.filter(venue=venue, date__gte=thirty_days_ago))
    profile_views_all = _sum(ProfileView.objects.filter(venue=venue))
    event_views_30d = _sum(EventView.objects.filter(event__venue=venue, date__gte=thirty_days_ago))
    event_views_all = _sum(EventView.objects.filter(event__venue=venue))

    rsvps = EventRSVP.objects.filter(event__venue=venue)
    total_going = rsvps.filter(status="going").count()
    total_interested = rsvps.filter(status="interested").count()

    # Per-event breakdown. Views and RSVPs are gathered separately, then
    # merged — annotating both aggregates in one query would multiply the
    # joins and inflate the counts.
    events = list(Event.objects.filter(venue=venue).order_by("-start_datetime")[:25])
    ids = [e.pk for e in events]
    views_by_event = {
        r["event"]: r["t"]
        for r in EventView.objects.filter(event__in=ids).values("event").annotate(t=Sum("count"))
    }
    rsvp_by_event = {}
    for r in EventRSVP.objects.filter(event__in=ids).values("event", "status").annotate(c=Count("id")):
        rsvp_by_event.setdefault(r["event"], {})[r["status"]] = r["c"]

    rows = [{
        "event": e,
        "views": views_by_event.get(e.pk, 0),
        "going": rsvp_by_event.get(e.pk, {}).get("going", 0),
        "interested": rsvp_by_event.get(e.pk, {}).get("interested", 0),
    } for e in events]

    return render(request, "venues/stats.html", {
        "venue": venue,
        "profile_views_30d": profile_views_30d,
        "profile_views_all": profile_views_all,
        "event_views_30d": event_views_30d,
        "event_views_all": event_views_all,
        "total_going": total_going,
        "total_interested": total_interested,
        "rows": rows,
    })


@require_GET
def profile_events(request, slug):
    """HTMX partial — upcoming or past events for a venue profile."""
    from apps.events.models import Event

    venue = get_object_or_404(VenueProfile, slug=slug, publish_status="published")
    show = request.GET.get("show", "upcoming")

    if show == "past":
        events = Event.objects.filter(
            is_published=True,
            start_datetime__lt=timezone.now(),
            venue=venue,
        ).select_related("venue").prefetch_related(
            "slots__creator"
        ).order_by("-start_datetime")[:10]
    else:
        events = Event.objects.filter(
            is_published=True,
            start_datetime__gte=timezone.now(),
            venue=venue,
        ).select_related("venue").prefetch_related(
            "slots__creator"
        ).order_by("start_datetime")[:10]

    return render(request, "venues/_profile_events.html", {
        "events": events,
        "venue": venue,
        "show": show,
    })


@login_required
@require_POST
def submit_for_review(request, slug):
    """Submit venue profile for admin review."""
    venue = get_object_or_404(VenueProfile, slug=slug)

    if not venue.can_be_edited_by(request.user):
        return HttpResponseForbidden()

    if venue.publish_status == "published":
        messages.info(request, "This venue is already published.")
    elif venue.publish_status == "pending":
        messages.info(request, "This venue is already pending review.")
    elif venue.is_suppressed:
        # An admin hid it, so only an admin can bring it back.
        messages.error(request, "This profile was hidden by the hub team. Please contact us if you'd like it restored.")
    else:
        venue.publish_status = "pending"
        venue.submitted_at = timezone.now()
        venue.save(update_fields=["publish_status", "submitted_at", "updated_at"])
        notify_admin_profile_submitted(venue)
        messages.success(request, "Your venue has been submitted for review.")

    return redirect("venues:edit", slug=venue.slug)


@login_required
def setup(request):
    """Create a new venue profile. A user can create multiple venues."""
    if request.method == "POST":
        form = VenueProfileForm(request.POST, request.FILES)
        if form.is_valid():
            venue = form.save(commit=False)
            venue.user = request.user
            venue.save()
            form.save_m2m()
            if "accept_bookings" in request.POST:
                AvailabilityType.turn_on("accepting-booking-requests", venue)
            return redirect("venues:detail", slug=venue.slug)
    else:
        form = VenueProfileForm()

    return render(request, "venues/setup.html", {
        "form": form,
        "accept_bookings": request.method != "POST" or "accept_bookings" in request.POST,
    })


@login_required
def edit(request, slug):
    """Edit a venue profile (owner or manager only)."""
    venue = get_object_or_404(VenueProfile, slug=slug)

    if not venue.can_be_edited_by(request.user):
        return HttpResponseForbidden()

    if request.method == "POST":
        form = VenueProfileForm(request.POST, request.FILES, instance=venue)
        if form.is_valid():
            with watch_profile(venue, request.user):
                form.save()
            return redirect("venues:detail", slug=venue.slug)
    else:
        form = VenueProfileForm(instance=venue)

    return render(request, "venues/edit.html", {"form": form, "venue": venue})


@login_required
def whats_on_now(request, slug):
    """Set or take down the short note on a venue's page (owner or manager only)."""
    venue = get_object_or_404(VenueProfile, slug=slug)
    if not venue.can_be_edited_by(request.user):
        return HttpResponseForbidden()

    form = WhatsOnNowForm(request.POST or None, instance=venue)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(
            request, "Your note is on your page." if venue.now_text else "Your page shows no note now.")
        return redirect("venues:detail", slug=venue.slug)
    return render(request, "venues/whats_on_now.html", {"form": form, "venue": venue})


# ---------------------------------------------------------------------------
# Featured items (owner or manager only)
# ---------------------------------------------------------------------------


@login_required
def featured(request, slug):
    """The list a venue manages its Featured section from."""
    venue = get_object_or_404(VenueProfile, slug=slug)
    if not venue.can_be_edited_by(request.user):
        return HttpResponseForbidden()
    items = list(venue.featured_items.all())
    return render(request, "venues/featured.html", {
        "venue": venue,
        "items": items,
        "limit": FeaturedItem.MAX_PER_VENUE,
        "is_full": len(items) >= FeaturedItem.MAX_PER_VENUE,
    })


@login_required
def featured_item(request, slug, pk=None):
    """Add an item, or edit the one given."""
    venue = get_object_or_404(VenueProfile, slug=slug)
    if not venue.can_be_edited_by(request.user):
        return HttpResponseForbidden()
    if pk:
        item = get_object_or_404(FeaturedItem, pk=pk, venue=venue)
    elif venue.featured_items.count() >= FeaturedItem.MAX_PER_VENUE:
        messages.error(
            request, f"You can feature up to {FeaturedItem.MAX_PER_VENUE} items. Delete one to add another.")
        return redirect("venues:featured", slug=venue.slug)
    else:
        item = FeaturedItem(venue=venue)

    form = FeaturedItemForm(request.POST or None, request.FILES or None, instance=item)
    if request.method == "POST" and form.is_valid():
        with watch_profile(venue, request.user):
            form.save()
        messages.success(request, f"{item.name} is on your page.")
        return redirect("venues:featured", slug=venue.slug)
    return render(request, "venues/featured_form.html", {"form": form, "venue": venue, "item": item})


@login_required
@require_POST
def delete_featured_item(request, slug, pk):
    venue = get_object_or_404(VenueProfile, slug=slug)
    if not venue.can_be_edited_by(request.user):
        return HttpResponseForbidden()
    item = get_object_or_404(FeaturedItem, pk=pk, venue=venue)
    with watch_profile(venue, request.user):
        item.delete()
    messages.success(request, f"{item.name} is no longer on your page.")
    return redirect("venues:featured", slug=venue.slug)


# ---------------------------------------------------------------------------
# Social links (HTMX-powered add/edit/delete)
# ---------------------------------------------------------------------------


def _get_editable_venue(request, slug):
    """Get a venue the current user can edit, or 403."""
    venue = get_object_or_404(VenueProfile, slug=slug)
    if not venue.can_be_edited_by(request.user):
        return None, HttpResponseForbidden()
    return venue, None


@login_required
def social_links(request, slug):
    """List social links for a venue (HTMX partial)."""
    venue, err = _get_editable_venue(request, slug)
    if err:
        return err
    return render(request, "venues/_social_links.html", {
        "venue": venue,
        "links": venue.social_links.all(),
    })


@login_required
def add_social_link(request, slug):
    """Add a social link to a venue via HTMX."""
    venue, err = _get_editable_venue(request, slug)
    if err:
        return err

    if request.method == "POST":
        form = VenueSocialLinkForm(request.POST)
        if form.is_valid():
            link = form.save(commit=False)
            link.venue = venue
            with watch_profile(venue, request.user):
                link.save()
            return render(request, "venues/_social_links.html", {
                "venue": venue,
                "links": venue.social_links.all(),
            })
    else:
        form = VenueSocialLinkForm()

    return render_inline_form(request, "venues/_social_link_form.html", {
        "form": form,
        "venue": venue,
    })


@login_required
def edit_social_link(request, slug, pk):
    """Edit a venue social link via HTMX."""
    venue, err = _get_editable_venue(request, slug)
    if err:
        return err
    link = get_object_or_404(VenueSocialLink, pk=pk, venue=venue)

    if request.method == "POST":
        form = VenueSocialLinkForm(request.POST, instance=link)
        if form.is_valid():
            with watch_profile(venue, request.user):
                form.save()
            return render(request, "venues/_social_links.html", {
                "venue": venue,
                "links": venue.social_links.all(),
            })
    else:
        form = VenueSocialLinkForm(instance=link)

    return render_inline_form(request, "venues/_social_link_form.html", {
        "form": form,
        "venue": venue,
        "link": link,
    })


@login_required
@require_POST
def delete_social_link(request, slug, pk):
    """Delete a venue social link via HTMX."""
    venue, err = _get_editable_venue(request, slug)
    if err:
        return err
    link = get_object_or_404(VenueSocialLink, pk=pk, venue=venue)
    with watch_profile(venue, request.user):
        link.delete()
    return render(request, "venues/_social_links.html", {
        "venue": venue,
        "links": venue.social_links.all(),
    })


# ---------------------------------------------------------------------------
# Contacts (HTMX-powered add/edit/delete)
# ---------------------------------------------------------------------------


def _contact_context(venue):
    return {"venue": venue, "contacts": venue.contacts.all()}


@login_required
def contacts(request, slug):
    """List contacts for a venue (HTMX partial)."""
    venue, err = _get_editable_venue(request, slug)
    if err:
        return err
    return render(request, "venues/_contacts.html", _contact_context(venue))


@login_required
def add_contact(request, slug):
    """Add a contact to a venue via HTMX."""
    venue, err = _get_editable_venue(request, slug)
    if err:
        return err

    if request.method == "POST":
        form = VenueContactForm(request.POST)
        if form.is_valid():
            contact = form.save(commit=False)
            contact.venue = venue
            with watch_profile(venue, request.user):
                contact.save()
            return render(request, "venues/_contacts.html", _contact_context(venue))
    else:
        form = VenueContactForm()

    return render_inline_form(request, "venues/_contact_form.html", {"form": form, "venue": venue})


@login_required
def edit_contact(request, slug, pk):
    """Edit a venue contact via HTMX."""
    venue, err = _get_editable_venue(request, slug)
    if err:
        return err
    contact = get_object_or_404(VenueContact, pk=pk, venue=venue)

    if request.method == "POST":
        form = VenueContactForm(request.POST, instance=contact)
        if form.is_valid():
            with watch_profile(venue, request.user):
                form.save()
            return render(request, "venues/_contacts.html", _contact_context(venue))
    else:
        form = VenueContactForm(instance=contact)

    return render_inline_form(request, "venues/_contact_form.html", {"form": form, "venue": venue, "contact": contact})


@login_required
@require_POST
def delete_contact(request, slug, pk):
    """Delete a venue contact via HTMX."""
    venue, err = _get_editable_venue(request, slug)
    if err:
        return err
    contact = get_object_or_404(VenueContact, pk=pk, venue=venue)
    with watch_profile(venue, request.user):
        contact.delete()
    return render(request, "venues/_contacts.html", _contact_context(venue))
