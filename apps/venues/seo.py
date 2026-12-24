"""
schema.org structured data (JSON-LD) for venues.
"""

from apps.core.rich_text import plain_text
from apps.core.seo import geo_coordinates, image_url, postal_address, same_as
from apps.core.site_url import site_url


def venue_ld(venue):
    schema_type = {
        "gallery": "ArtGallery",
        "cafe": "CafeOrCoffeeShop",
        "theater": "PerformingArtsTheater",
    }.get(venue.venue_type, "MusicVenue")
    data = {
        "@context": "https://schema.org",
        "@type": schema_type,
        "name": venue.name,
        "url": site_url(venue.get_absolute_url()),
    }
    if venue.address:
        data["address"] = postal_address(venue.address)
        if venue.address.has_coordinates:
            data["geo"] = geo_coordinates(venue.address)
    if venue.profile_image:
        data["image"] = image_url(venue.profile_image)
    if venue.description:
        data["description"] = " ".join(plain_text(venue.description).split())[:300]
    same = same_as(venue)
    if same:
        data["sameAs"] = same
    if venue.capacity:
        data["maximumAttendeeCapacity"] = venue.capacity
    return data
