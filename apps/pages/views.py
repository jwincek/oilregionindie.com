from django.conf import settings
from django.http import Http404, JsonResponse
from django.shortcuts import redirect, render
from django.templatetags.static import static
from django.views.decorators.cache import cache_control
from django.views.decorators.http import require_safe
from wagtail.views import serve

from apps.core.theming import theme_colors

from .models import SiteBranding


@require_safe
@cache_control(public=True, max_age=3600)
def web_manifest(request):
    """Tells browsers what to call the site, and which icon to use, if installed."""
    branding = SiteBranding.load(request_or_site=request)
    name = branding.site_name or settings.WAGTAIL_SITE_NAME

    if branding.app_icon:
        # Small uploads aren't enlarged, and a wrong size makes browsers skip
        # the icon, so give the real one.
        renditions = [
            branding.app_icon.get_rendition(f"fill-{size}x{size}-c100|format-png") for size in (192, 512)
        ]
        icons = [
            {"src": r.url, "sizes": f"{r.width}x{r.height}", "type": "image/png"} for r in renditions
        ]
    else:
        icons = [
            {"src": static("icon-192.png"), "sizes": "192x192", "type": "image/png"},
            {"src": static("icon-512.png"), "sizes": "512x512", "type": "image/png"},
            # Android crops this one to its own icon shape.
            {"src": static("icon-maskable-512.png"), "sizes": "512x512", "type": "image/png",
             "purpose": "maskable"},
        ]

    return JsonResponse(
        {
            "id": "/",
            "name": name,
            "short_name": name,
            "description": branding.tagline,
            "start_url": "/",
            "scope": "/",
            "display": "standalone",
            **theme_colors(branding.active_theme),
            "icons": icons,
        },
        content_type="application/manifest+json",
    )


@require_safe
def get_app(request):
    """How to install the site, or follow its events in a calendar."""
    return render(request, "pages/get_app.html")


@require_safe
def contact(request):
    """The hub's own Contact page if it has made one, or else the feedback page."""
    try:
        return serve(request, "contact/")
    except Http404:
        return redirect("/feedback/")
