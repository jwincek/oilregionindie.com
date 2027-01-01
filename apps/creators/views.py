import json

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.core.validators import URLValidator
from django.db import models
from django.db.models import Q
from django.utils import timezone
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_GET, require_POST

from apps.core.facets import decorate_options, facet_counts
from apps.core.image_utils import MAX_MEGAPIXELS, check_image_size
from apps.core.inline_forms import render_inline_form
from apps.core.models import AvailabilityType
from apps.core.notifications import notify_admin_profile_submitted
from apps.core.paging import paginate
from apps.core.profile_changes import watch_profile
from apps.core.rich_text import text_contains

from .embeds import clean_embed, fetch_embed, render_media_embed
from .forms import CreatorProfileForm, CreatorSocialLinkForm, MediaItemForm
from .models import CreatorProfile, CreatorSocialLink, Discipline, Genre, MediaItem, Skill, media_type_for


@require_GET
def directory(request):
    """Browsable creator directory with filtering."""
    base = CreatorProfile.objects.filter(
        publish_status="published"
    ).select_related("user").prefetch_related(
        "disciplines", "availabilities__availability_type"
    )

    profile_type = request.GET.get("profile_type") or ""
    discipline_slug = request.GET.get("discipline") or ""
    skill_slug = request.GET.get("skill") or ""
    genre_slug = request.GET.get("genre") or ""
    availability_slug = request.GET.get("availability") or ""
    location = request.GET.get("location") or ""

    # Each filter as an applier — taken together they're the structured
    # filter state. Text search (`q`) is applied separately at the end and
    # does not feed into facet counts (it composes badly with the search
    # backend's result type and would slow the page down).
    def _apply_profile_type(qs):
        return qs.filter(profile_type=profile_type) if profile_type else qs

    def _apply_discipline(qs):
        return qs.filter(disciplines__slug=discipline_slug) if discipline_slug else qs

    def _apply_skill(qs):
        return qs.filter(skills__slug=skill_slug) if skill_slug else qs

    def _apply_genre(qs):
        return qs.filter(genres__slug=genre_slug) if genre_slug else qs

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
            Q(location__icontains=location) | Q(home_region__icontains=location)
        )

    appliers = {
        "profile_type": _apply_profile_type,
        "discipline": _apply_discipline,
        "skill": _apply_skill,
        "genre": _apply_genre,
        "availability": _apply_availability,
        "location": _apply_location,
    }

    def _filtered_except(skip):
        qs = base
        for name, fn in appliers.items():
            if name != skip:
                qs = fn(qs)
        return qs

    # Facet counts — each dropdown's options reflect "what would happen if
    # I changed just this filter, holding the others constant."
    profile_type_counts = facet_counts(_filtered_except("profile_type"), "profile_type")
    discipline_counts = facet_counts(_filtered_except("discipline"), "disciplines__slug")
    skill_counts = facet_counts(_filtered_except("skill"), "skills__slug")
    genre_counts = facet_counts(_filtered_except("genre"), "genres__slug")
    availability_counts = facet_counts(
        _filtered_except("availability"),
        "availabilities__availability_type__slug",
    )

    # Apply all structured filters for the actual result set.
    creators = base
    for fn in appliers.values():
        creators = fn(creators)

    # Search — Wagtail full-text search with ORM fallback
    query = request.GET.get("q")
    if query:
        creators = creators.distinct()
        from wagtail.search.backends import get_search_backend
        try:
            search_results = get_search_backend().search(query, creators)
            if search_results.count():
                creators = search_results
            else:
                creators = creators.filter(
                    Q(display_name__icontains=query) | text_contains("bio", query)
                    | Q(location__icontains=query) | Q(home_region__icontains=query)
                )
        except Exception:
            creators = creators.filter(
                Q(display_name__icontains=query) | text_contains("bio", query)
                | Q(location__icontains=query) | Q(home_region__icontains=query)
            )
    else:
        creators = creators.distinct()

    # Decorated option lists for the dropdowns: include count, drop zeros
    # except for the currently-selected value.
    profile_type_options = decorate_options(
        list(CreatorProfile.ProfileType.choices),
        profile_type_counts, profile_type,
    )
    discipline_options = decorate_options(
        Discipline.objects.all(), discipline_counts, discipline_slug,
    )
    genre_options = decorate_options(
        Genre.objects.all(), genre_counts, genre_slug,
    )
    availability_options = decorate_options(
        AvailabilityType.for_creators(), availability_counts, availability_slug,
    )
    skills_qs = Skill.objects.select_related("discipline")
    if discipline_slug:
        skills_qs = skills_qs.filter(discipline__slug=discipline_slug)
    skill_options = decorate_options(
        skills_qs, skill_counts, skill_slug,
        extras={"discipline": lambda s: s.discipline.name if s.discipline_id else ""},
    )

    # Resolve labels for searchable selects
    current_skill_label = ""
    if skill_slug:
        s = Skill.objects.filter(slug=skill_slug).select_related("discipline").first()
        if s:
            current_skill_label = f"{s.name} ({s.discipline.name})" if not discipline_slug else s.name

    current_genre_label = ""
    if genre_slug:
        g = Genre.objects.filter(slug=genre_slug).first()
        if g:
            current_genre_label = g.name

    template = "creators/_creator_list.html" if request.htmx else "creators/directory.html"

    return render(request, template, {
        "creators": paginate(request, creators, 24),
        "profile_type_options": profile_type_options,
        "discipline_options": discipline_options,
        "skill_options": skill_options,
        "genre_options": genre_options,
        "availability_options": availability_options,
        "current_profile_type": profile_type,
        "current_discipline": discipline_slug,
        "current_skill": skill_slug,
        "current_skill_label": current_skill_label,
        "current_genre": genre_slug,
        "current_genre_label": current_genre_label,
        "current_availability": availability_slug,
        "current_location": location or "",
        "query": query or "",
    })


@require_GET
def detail(request, slug):
    """Individual creator profile page. Owners can preview unpublished profiles."""
    creator = get_object_or_404(
        CreatorProfile.objects.prefetch_related(
            "disciplines", "genres", "skills__discipline",
            "media_items", "products",
            "members__member__disciplines",
            "memberships__group",
        ),
        slug=slug,
    )

    can_edit = creator.can_be_edited_by(request.user)

    # Only published profiles are visible to the public
    if not creator.is_published and not can_edit:
        raise Http404

    is_following = (
        request.user.is_authenticated
        and hasattr(request.user, "profile")
        and request.user.profile.followed_creators.filter(pk=creator.pk).exists()
    )
    is_blocked = (
        request.user.is_authenticated
        and creator.user is not None
        and request.user != creator.user
        and request.user.profile.has_blocked(creator.user)
    )

    # Track profile view (don't count the people who run the profile)
    if creator.is_published and not can_edit:
        from apps.core.models import ProfileView
        ProfileView.record_view(creator=creator)

    from apps.events.models import Endorsement, Event
    upcoming_events = Event.objects.filter(
        Event.not_over(),
        is_published=True,
        creators=creator,
    ).select_related("venue").order_by("start_datetime")[:5]

    # Unclaimed profiles have no one behind them to answer a booking.
    is_accepting_bookings = creator.is_claimed and creator.availabilities.filter(
        availability_type__slug="available-for-booking",
        is_active=True,
    ).exists()

    # Similar creators — share disciplines or skills
    similar_creators = CreatorProfile.objects.filter(
        publish_status="published",
    ).filter(
        Q(disciplines__in=creator.disciplines.all()) |
        Q(skills__in=creator.skills.all())
    ).exclude(pk=creator.pk).select_related("user").prefetch_related("disciplines").distinct()[:4]

    return render(request, "creators/detail.html", {
        "creator": creator,
        "is_preview": not creator.is_published,
        "can_edit": can_edit,
        "shop_products": [p for p in creator.products.all() if p.is_active],
        "shop_groups": creator.product_groups.filter(is_active=True),
        "is_following": is_following,
        "is_blocked": is_blocked,
        "upcoming_events": upcoming_events,
        "is_accepting_bookings": is_accepting_bookings,
        "similar_creators": similar_creators,
        "endorsements": Endorsement.visible().filter(creator=creator),
    })


@require_GET
def profile_events(request, slug):
    """HTMX partial — upcoming or past events for a creator profile."""
    from apps.events.models import Event

    creator = get_object_or_404(CreatorProfile, slug=slug)
    if not creator.is_published and not creator.can_be_edited_by(request.user):
        raise Http404
    show = request.GET.get("show", "upcoming")

    if show == "past":
        events = Event.objects.filter(
            ~Event.not_over(),
            is_published=True,
            creators=creator,
        ).select_related("venue").order_by("-start_datetime")[:10]
    else:
        events = Event.objects.filter(
            Event.not_over(),
            is_published=True,
            creators=creator,
        ).select_related("venue").order_by("start_datetime")[:5]

    return render(request, "creators/_profile_events.html", {
        "events": events,
        "creator": creator,
        "show": show,
    })


def _editable_profile(request, slug):
    """
    The profile an editing page is for: the user's main one, or with a slug, any
    that they own or manage. The shop is not included: commerce looks up the owner.
    """
    if slug is None:
        profile = CreatorProfile.main_for(request.user)
        if profile is None:
            raise Http404
        return profile
    return get_object_or_404(CreatorProfile.run_by(request.user), slug=slug)


@login_required
def stats(request, slug=None):
    """Profile analytics for the current creator."""
    from datetime import timedelta
    from apps.core.models import ProfileView

    profile = _editable_profile(request, slug)

    today = timezone.localdate()
    thirty_days_ago = today - timedelta(days=30)

    # View counts for the last 30 days
    daily_views = list(
        ProfileView.objects.filter(
            creator=profile, date__gte=thirty_days_ago
        ).order_by("date").values_list("date", "count")
    )

    total_views_30d = sum(c for _, c in daily_views)
    total_views_all = ProfileView.objects.filter(creator=profile).aggregate(
        total=models.Sum("count")
    )["total"] or 0

    follower_count = profile.followers.count()

    return render(request, "creators/stats.html", {
        "profile": profile,
        "daily_views": daily_views,
        "total_views_30d": total_views_30d,
        "total_views_all": total_views_all,
        "follower_count": follower_count,
    })


def _chosen_json(form, name):
    """What's picked in a multi-select: as just sent, otherwise as saved."""
    return json.dumps([str(value) for value in form[name].value() or []])


@login_required
def setup(request):
    """Make a profile: the first one, or another page for a band or collective."""
    if request.method == "POST":
        form = CreatorProfileForm(request.POST, request.FILES, owner=request.user)
        if form.is_valid():
            profile = form.save(commit=False)
            profile.user = request.user
            profile.save()
            form.save_m2m()
            # Sync disciplines from selected skills
            profile.sync_disciplines_from_skills()
            if "accept_bookings" in request.POST:
                AvailabilityType.turn_on("available-for-booking", profile)
            return redirect("creators:detail", slug=profile.slug)
    else:
        form = CreatorProfileForm(owner=request.user)

    skill_options = json.dumps([
        {"value": str(s.pk), "label": f"{s.name} ({s.discipline.name})"}
        for s in Skill.objects.select_related("discipline").order_by("discipline__name", "name")
    ])
    genre_options = json.dumps([
        {"value": str(g.pk), "label": g.name}
        for g in Genre.objects.order_by("name")
    ])

    return render(request, "creators/setup.html", {
        "form": form,
        "existing_profiles": CreatorProfile.owned_by(request.user),
        "skill_options_json": skill_options,
        "genre_options_json": genre_options,
        "selected_skills_json": _chosen_json(form, "skills"),
        "selected_genres_json": _chosen_json(form, "genres"),
        "accept_bookings": request.method != "POST" or "accept_bookings" in request.POST,
    })


@login_required
def edit(request, slug=None):
    """Edit existing creator profile."""
    profile = _editable_profile(request, slug)

    if request.method == "POST":
        form = CreatorProfileForm(request.POST, request.FILES, instance=profile)
        if form.is_valid():
            with watch_profile(profile, request.user):
                form.save()
            return redirect("creators:detail", slug=profile.slug)
    else:
        form = CreatorProfileForm(instance=profile)

    skill_options = json.dumps([
        {"value": str(s.pk), "label": f"{s.name} ({s.discipline.name})"}
        for s in Skill.objects.select_related("discipline").order_by("discipline__name", "name")
    ])
    genre_options = json.dumps([
        {"value": str(g.pk), "label": g.name}
        for g in Genre.objects.order_by("name")
    ])

    return render(request, "creators/edit.html", {
        "form": form,
        "profile": profile,
        "skill_options_json": skill_options,
        "genre_options_json": genre_options,
        "selected_skills_json": _chosen_json(form, "skills"),
        "selected_genres_json": _chosen_json(form, "genres"),
    })


@login_required
@require_POST
def submit_for_review(request, slug=None):
    """Submit creator profile for admin review."""
    profile = _editable_profile(request, slug)

    if profile.publish_status == "published":
        messages.info(request, "Your profile is already published.")
    elif profile.publish_status == "pending":
        messages.info(request, "Your profile is already pending review.")
    elif profile.is_suppressed:
        # An admin hid it, so only an admin can bring it back.
        messages.error(request, "This profile was hidden by the hub team. Please contact us if you'd like it restored.")
    else:
        profile.publish_status = "pending"
        profile.submitted_at = timezone.now()
        profile.save(update_fields=["publish_status", "submitted_at", "updated_at"])
        notify_admin_profile_submitted(profile)
        messages.success(request, "Your profile has been submitted for review.")

    return redirect("creators:edit", slug=profile.slug)


@login_required
def media_items(request, slug=None):
    """List media items for the current user's profile (HTMX partial)."""
    profile = _editable_profile(request, slug)
    return render(request, "creators/_media_items.html", {
        "profile": profile,
        "items": profile.media_items.all(),
    })


@login_required
def add_media(request, slug=None):
    """Add a media item to the creator's profile."""
    profile = _editable_profile(request, slug)

    if request.method == "POST":
        form = MediaItemForm(request.POST, request.FILES)
        if form.is_valid():
            media = form.save(commit=False)
            media.creator = profile
            media.save()
            if request.htmx:
                return render(request, "creators/_media_items.html", {
                    "profile": profile,
                    "items": profile.media_items.all(),
                })
            return redirect("creators:edit", slug=profile.slug)
    else:
        form = MediaItemForm()

    if request.htmx:
        return render_inline_form(request, "creators/_media_form.html", {"form": form, "profile": profile})
    return render(request, "creators/add_media.html", {"form": form, "profile": profile})


@login_required
@require_GET
def preview_embed(request, slug=None):
    """Show the player a media link will get, before it is saved (HTMX)."""
    _editable_profile(request, slug)
    url = request.GET.get("embed_url", "").strip()
    try:
        URLValidator(schemes=["http", "https"])(url)
    except ValidationError:
        return render(request, "creators/_media_preview.html", {"invalid": True})
    data = fetch_embed(url) or {}
    return render(request, "creators/_media_preview.html", {
        "title": data.get("title", ""),
        "has_player": bool(clean_embed(data.get("html"))),
        "preview": render_media_embed(data.get("html"), url),
    })


@login_required
@require_POST
def bulk_upload_media(request, slug=None):
    """Upload multiple image files at once as media items."""
    profile = _editable_profile(request, slug)
    files = request.FILES.getlist("files")

    if not files:
        messages.error(request, "No files selected.")
        return render(request, "creators/_media_items.html", {
            "profile": profile,
            "items": profile.media_items.all(),
        })

    next_order = profile.media_items.count()
    created = 0
    rejected = []
    too_large = []
    for f in files:
        # Go by the file name: it decides how the file is served later, while
        # the content type is whatever the browser claimed.
        media_type = media_type_for(f.name)
        if media_type is None:
            rejected.append(f.name)
            continue
        if media_type == MediaItem.MediaType.IMAGE:
            try:
                check_image_size(f)
            except ValidationError:
                too_large.append(f.name)
                continue

        MediaItem.objects.create(
            creator=profile,
            title=f.name.rsplit(".", 1)[0].replace("-", " ").replace("_", " ").title(),
            media_type=media_type,
            file=f,
            sort_order=next_order + created,
        )
        created += 1

    if request.htmx:
        return render(request, "creators/_media_items.html", {
            "profile": profile,
            "items": profile.media_items.all(),
            "rejected": rejected,
            "too_large": too_large,
        })
    if rejected:
        messages.error(request, f"Not an image, audio, or video file: {', '.join(rejected)}")
    if too_large:
        messages.error(request, f"Too large (over {MAX_MEGAPIXELS} megapixels): {', '.join(too_large)}")
    if created:
        messages.success(request, f"Uploaded {created} file(s).")
    return redirect("creators:edit", slug=profile.slug)


@login_required
def edit_media(request, pk, slug=None):
    """Edit a media item via HTMX."""
    profile = _editable_profile(request, slug)
    item = get_object_or_404(MediaItem, pk=pk, creator=profile)

    if request.method == "POST":
        form = MediaItemForm(request.POST, request.FILES, instance=item)
        if form.is_valid():
            form.save()
            return render(request, "creators/_media_items.html", {
                "profile": profile,
                "items": profile.media_items.all(),
            })
    else:
        form = MediaItemForm(instance=item)

    return render_inline_form(request, "creators/_media_form.html", {
        "form": form,
        "profile": profile,
        "item": item,
    })


@login_required
@require_POST
def delete_media(request, pk, slug=None):
    """Delete a media item via HTMX."""
    profile = _editable_profile(request, slug)
    item = get_object_or_404(MediaItem, pk=pk, creator=profile)
    item.delete()
    return render(request, "creators/_media_items.html", {
        "profile": profile,
        "items": profile.media_items.all(),
    })


# ---------------------------------------------------------------------------
# Social links (HTMX-powered add/edit/delete)
# ---------------------------------------------------------------------------


@login_required
def social_links(request, slug=None):
    """List social links for the current user's profile (HTMX partial)."""
    profile = _editable_profile(request, slug)
    return render(request, "creators/_social_links.html", {
        "profile": profile,
        "links": profile.social_links.all(),
    })


@login_required
def add_social_link(request, slug=None):
    """Add a social link via HTMX."""
    profile = _editable_profile(request, slug)

    if request.method == "POST":
        form = CreatorSocialLinkForm(request.POST)
        if form.is_valid():
            link = form.save(commit=False)
            link.creator = profile
            with watch_profile(profile, request.user):
                link.save()
            # Return the full link list so the UI updates
            return render(request, "creators/_social_links.html", {
                "profile": profile,
                "links": profile.social_links.all(),
            })
    else:
        form = CreatorSocialLinkForm()

    return render_inline_form(request, "creators/_social_link_form.html", {
        "form": form,
        "profile": profile,
        "action_url": "creators:add_social_link",
    })


@login_required
def edit_social_link(request, pk, slug=None):
    """Edit an existing social link via HTMX."""
    profile = _editable_profile(request, slug)
    link = get_object_or_404(CreatorSocialLink, pk=pk, creator=profile)

    if request.method == "POST":
        form = CreatorSocialLinkForm(request.POST, instance=link)
        if form.is_valid():
            with watch_profile(profile, request.user):
                form.save()
            return render(request, "creators/_social_links.html", {
                "profile": profile,
                "links": profile.social_links.all(),
            })
    else:
        form = CreatorSocialLinkForm(instance=link)

    return render_inline_form(request, "creators/_social_link_form.html", {
        "form": form,
        "profile": profile,
        "action_url": "creators:edit_social_link",
        "link": link,
    })


@login_required
@require_POST
def delete_social_link(request, pk, slug=None):
    """Delete a social link via HTMX."""
    profile = _editable_profile(request, slug)
    link = get_object_or_404(CreatorSocialLink, pk=pk, creator=profile)
    with watch_profile(profile, request.user):
        link.delete()
    return render(request, "creators/_social_links.html", {
        "profile": profile,
        "links": profile.social_links.all(),
    })
