"""
Full addresses for places with no request to build them from, such as
emails and structured data.
"""

from django.conf import settings


def site_url(path):
    """Prefix a path with WAGTAILADMIN_BASE_URL, the site's canonical base."""
    return settings.WAGTAILADMIN_BASE_URL.rstrip("/") + (path or "")
