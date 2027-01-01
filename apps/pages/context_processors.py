from urllib.parse import urlencode

from django.conf import settings
from django.urls import reverse


def _sign_in_next(request):
    """What to add to a sign-in or sign-up link, to come back here afterwards."""
    if request.path.startswith(reverse("account_login").removesuffix("login/")):
        # Going between signing in and signing up keeps the page they came from.
        page = request.GET.get("next") or request.POST.get("next")
    else:
        page = request.get_full_path()
    return "?" + urlencode({"next": page}) if page and page != "/" else ""


def site_settings(request):
    """Make site-wide settings available in all templates."""
    from .models import SiteBranding
    branding = SiteBranding.load(request_or_site=request)
    ctx = {
        "site_branding": branding,
        "SITE_NAME": branding.site_name or getattr(settings, "WAGTAIL_SITE_NAME", "Oil Region Creative Hub"),
        # Canonical absolute base (no trailing slash) for OpenGraph image
        # URLs — matches apps.core.site_url so OG and JSON-LD agree.
        "CANONICAL_BASE_URL": getattr(settings, "WAGTAILADMIN_BASE_URL", "").rstrip("/"),
        "STRIPE_PUBLIC_KEY": getattr(settings, "STRIPE_PUBLIC_KEY", ""),
        "SOFT_LAUNCH": getattr(settings, "SOFT_LAUNCH", False),
        "FEEDBACK_BUTTON": getattr(settings, "FEEDBACK_BUTTON", False),
        "FEATURE_COMMERCE": getattr(settings, "FEATURE_COMMERCE", True),
        "FEATURE_COMMUNITY": getattr(settings, "FEATURE_COMMUNITY", True),
        "active_theme": branding.active_theme or "default",
    }
    ctx["sign_in_next"] = _sign_in_next(request)
    if hasattr(request, "user") and request.user.is_authenticated:
        ctx["unread_notification_count"] = request.user.notifications.filter(
            is_read=False
        ).count()

        # Count pending booking requests needing response
        from django.db.models import Q
        from apps.creators.models import CreatorProfile
        from apps.events.models import BookingRequest
        booking_filters = Q()
        managed_creators = list(request.user.managed_creator_profiles.order_by("display_name"))
        ctx["managed_creators"] = managed_creators
        own_creators = list(CreatorProfile.owned_by(request.user))
        ctx["own_creators"] = own_creators
        creator_ids = [creator.pk for creator in own_creators + managed_creators]
        if creator_ids:
            booking_filters |= Q(creator_id__in=creator_ids)
        venue_ids = list(request.user.venue_profiles.values_list("pk", flat=True))
        managed_ids = list(request.user.managed_venue_profiles.values_list("pk", flat=True))
        for vid in set(venue_ids + managed_ids):
            booking_filters |= Q(venue_id=vid)
        ctx["runs_a_page"] = bool(booking_filters)
        if booking_filters:
            ctx["pending_booking_count"] = BookingRequest.objects.filter(
                booking_filters, status="pending"
            ).exclude(initiated_by=request.user).distinct().count()
        else:
            ctx["pending_booking_count"] = 0

    return ctx
