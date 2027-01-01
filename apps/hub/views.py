"""
Views that combine several feature apps: global search and the admin dashboard.
"""

import logging
from datetime import timedelta

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.decorators import login_required
from django.db.models import Q
from django.http import HttpResponse, HttpResponseForbidden
from django.shortcuts import render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_GET
from wagtail.search.backends import get_search_backend
from wagtail.search.query import And, PlainText

from apps.community.models import CommunityPost, Opportunity
from apps.core.models import Feedback, ModerationSettings, ProfileChange, Report
from apps.core.rich_text import text_contains
from apps.core.site_url import site_url
from apps.creators.models import CreatorProfile
from apps.events.models import BookingRequest, Event
from apps.venues.models import VenueProfile

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Global search
# ---------------------------------------------------------------------------


def _search_posts(backend, query, limit=8):
    """
    Posts containing every word, best match first, then partial matches
    ("guitar" in "guitars"), newest first. The index only knows whole words,
    and doesn't know posts made before update_index was last run.
    """
    posts = CommunityPost.visible().filter(parent__isnull=True)
    # One subquery per word. A single PlainText(operator="and") would score a
    # post near zero when its words are split between the title and the body.
    words = [w for w in query.split() if any(c.isalnum() for c in w)][:10]
    try:
        ranked = list(
            backend.search(And([PlainText(w) for w in words]), posts)[:limit]
        ) if words else []
    except Exception:
        logger.exception("Post search index failed; using partial matches only")
        ranked = []
    partial = posts.filter(
        Q(title__icontains=query) | Q(body__icontains=query)
    ).exclude(pk__in=[post.pk for post in ranked]).order_by("-created_at")
    return ranked + list(partial[:limit - len(ranked)])


@require_GET
def search(request):
    """Search across creators, venues, events, and community posts."""
    query = request.GET.get("q", "").strip()

    results = {
        "creators": [],
        "venues": [],
        "events": [],
        "posts": [],
        "opportunities": [],
    }

    if query:
        # Wagtail full-text search for indexed models (with ORM fallback)
        backend = get_search_backend()

        creator_qs = CreatorProfile.objects.filter(
            publish_status="published"
        ).select_related("user").prefetch_related("disciplines")
        try:
            cr = backend.search(query, creator_qs)
            results["creators"] = cr[:8] if cr.count() else creator_qs.filter(
                Q(display_name__icontains=query) | text_contains("bio", query) | Q(location__icontains=query)
            ).distinct()[:8]
        except Exception:
            results["creators"] = creator_qs.filter(
                Q(display_name__icontains=query) | text_contains("bio", query)
            ).distinct()[:8]

        venue_qs = VenueProfile.objects.filter(
            publish_status="published"
        ).select_related("user")
        try:
            vr = backend.search(query, venue_qs)
            results["venues"] = vr[:8] if vr.count() else venue_qs.filter(
                Q(name__icontains=query) | text_contains("description", query) | Q(city__icontains=query)
            ).distinct()[:8]
        except Exception:
            results["venues"] = venue_qs.filter(
                Q(name__icontains=query) | text_contains("description", query)
            ).distinct()[:8]

        event_qs = Event.objects.filter(
            is_published=True, start_datetime__gte=timezone.now()
        ).select_related("venue", "created_by")
        try:
            er = backend.search(query, event_qs)
            results["events"] = er[:8] if er.count() else event_qs.filter(
                Q(title__icontains=query) | text_contains("description", query)
            ).distinct()[:8]
        except Exception:
            results["events"] = event_qs.filter(
                Q(title__icontains=query) | text_contains("description", query)
            ).distinct()[:8]

        if settings.FEATURE_COMMUNITY:
            results["posts"] = _search_posts(backend, query)
            results["opportunities"] = Opportunity.open().filter(
                Q(title__icontains=query) | Q(organization__icontains=query)
                | Q(description__icontains=query) | Q(area__icontains=query))[:8]

    total = sum(len(r) for r in results.values())

    return render(request, "hub/search.html", {
        "query": query,
        "results": results,
        "total": total,
    })


# ---------------------------------------------------------------------------
# Admin dashboard
# ---------------------------------------------------------------------------


@login_required
def admin_dashboard(request):
    """Overview dashboard for site administrators."""
    if not request.user.is_staff:
        return HttpResponseForbidden()

    User = get_user_model()
    now = timezone.now()
    seven_days_ago = now - timedelta(days=7)
    thirty_days_ago = now - timedelta(days=30)

    # Pending reviews
    pending_creators = CreatorProfile.objects.filter(publish_status="pending").select_related("user")
    pending_venues = VenueProfile.objects.filter(publish_status="pending").select_related("user")

    # Open reports
    open_reports = Report.objects.filter(status="pending").order_by("-created_at")[:10]

    # Recent signups
    recent_users = User.objects.order_by("-date_joined")[:10]

    # Key metrics
    metrics = {
        "total_users": User.objects.count(),
        "users_7d": User.objects.filter(date_joined__gte=seven_days_ago).count(),
        "total_creators": CreatorProfile.objects.filter(publish_status="published").count(),
        "total_venues": VenueProfile.objects.filter(publish_status="published").count(),
        "upcoming_events": Event.objects.filter(is_published=True, start_datetime__gte=now).count(),
        "posts_30d": CommunityPost.visible().filter(parent__isnull=True, created_at__gte=thirty_days_ago).count(),
        "pending_bookings": BookingRequest.objects.filter(status="pending").count(),
        "open_reports": Report.objects.filter(status="pending").count(),
        "new_feedback": Feedback.objects.filter(status=Feedback.Status.NEW).count(),
    }

    return render(request, "hub/admin_dashboard.html", {
        "pending_creators": pending_creators,
        "pending_venues": pending_venues,
        "pending_events": Event.objects.filter(
            awaiting_review=True).select_related("created_by").order_by("created_at"),
        "pending_opportunities": Opportunity.objects.filter(
            status=Opportunity.Status.WAITING).select_related("posted_by").order_by("created_at"),
        "open_reports": open_reports,
        "new_feedback": Feedback.objects.filter(status=Feedback.Status.NEW)[:10],
        "changed_profiles": ProfileChange.objects.filter(
            is_checked=False).select_related("creator", "venue")[:10],
        "profile_alerts_on": ModerationSettings.load().alert_on_profile_changes,
        "recent_users": recent_users,
        "metrics": metrics,
    })


# ---------------------------------------------------------------------------
# robots.txt
# ---------------------------------------------------------------------------


@require_GET
def robots_txt(request):
    if settings.HIDE_FROM_SEARCH:
        # Not "Disallow": see HideFromSearchMiddleware.
        return HttpResponse("User-agent: *\nAllow: /\n", content_type="text/plain")
    # The Sitemap line has to be a full address; crawlers may skip a path.
    sitemap = site_url(reverse("django.contrib.sitemaps.views.sitemap"))
    return HttpResponse(
        f"User-agent: *\nAllow: /\nSitemap: {sitemap}\n",
        content_type="text/plain",
    )
