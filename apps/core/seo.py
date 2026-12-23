"""
Shared pieces of schema.org structured data (JSON-LD). Each app builds the
data for its own models in its seo.py, and the model returns it from a
structured_data() method. The {% structured_data_script %} template tag
renders any object that has one.

Absolute URLs use WAGTAILADMIN_BASE_URL (the site's canonical base),
so no request is needed.
"""

from .site_url import site_url


def image_url(img):
    """Full address of an uploaded image. Object storage already gives one."""
    if not img:
        return None
    return img.url if img.url.startswith(("http://", "https://")) else site_url(img.url)


def postal_address(addr):
    p = {"@type": "PostalAddress"}
    if addr.street:
        p["streetAddress"] = addr.street
    if addr.city:
        p["addressLocality"] = addr.city
    if addr.state:
        p["addressRegion"] = addr.state
    if addr.zip_code:
        p["postalCode"] = addr.zip_code
    p["addressCountry"] = addr.country or "US"
    return p


def geo_coordinates(addr):
    return {
        "@type": "GeoCoordinates",
        "latitude": float(addr.latitude),
        "longitude": float(addr.longitude),
    }


def same_as(profile):
    """sameAs: the profile's website plus every social/Google-Business link
    — tells search engines these external profiles are the same entity."""
    links = []
    if getattr(profile, "website", ""):
        links.append(profile.website)
    links += [link.url for link in profile.social_links.all()]
    return links
