"""
schema.org structured data (JSON-LD) for events.
"""

from apps.core.rich_text import plain_text
from apps.core.seo import geo_coordinates, image_url, postal_address
from apps.core.site_url import site_url


def event_ld(event):
    concert_types = {"concert", "open_mic", "festival"}
    data = {
        "@context": "https://schema.org",
        "@type": "MusicEvent" if event.event_type in concert_types else "Event",
        "name": event.title,
        "startDate": event.start_datetime.isoformat(),
        "url": site_url(event.get_absolute_url()),
        "eventStatus": {
            "scheduled": "https://schema.org/EventScheduled",
            "cancelled": "https://schema.org/EventCancelled",
            "postponed": "https://schema.org/EventPostponed",
        }.get(event.status, "https://schema.org/EventScheduled"),
    }
    if event.end_datetime:
        data["endDate"] = event.end_datetime.isoformat()
    if event.description:
        data["description"] = " ".join(plain_text(event.description).split())[:300]
    if event.poster_image:
        data["image"] = image_url(event.poster_image)

    if event.is_virtual:
        data["eventAttendanceMode"] = "https://schema.org/OnlineEventAttendanceMode"
        if event.stream_url:
            data["location"] = {"@type": "VirtualLocation", "url": event.stream_url}
    else:
        data["eventAttendanceMode"] = "https://schema.org/OfflineEventAttendanceMode"
        loc = {"@type": "Place", "name": event.location_display}
        addr = event.map_address
        if addr:
            loc["address"] = postal_address(addr)
            if addr.has_coordinates:
                loc["geo"] = geo_coordinates(addr)
        data["location"] = loc

    if event.is_free:
        data["isAccessibleForFree"] = True
    elif event.ticket_price_cents:
        offer = {
            "@type": "Offer",
            "price": f"{event.ticket_price_cents / 100:.2f}",
            "priceCurrency": "USD",
        }
        if event.ticket_url:
            offer["url"] = event.ticket_url
        data["offers"] = offer

    performers = []
    for slot in event.lineup:
        if slot.creator:
            performers.append({
                "@type": "MusicGroup" if slot.creator.is_group else "Person",
                "name": slot.creator.display_name,
                "url": site_url(slot.creator.get_absolute_url()),
            })
        elif slot.guest_name:
            performers.append({"@type": "PerformingGroup", "name": slot.guest_name})
    if performers:
        data["performer"] = performers

    # Not a page that visitors can't open yet.
    organizer = next((
        page for page in (event.organizing_creator, event.organizing_venue)
        if page and page.is_published
    ), None)
    if organizer:
        data["organizer"] = {
            "@type": "MusicGroup" if getattr(organizer, "is_group", False) else "Organization",
            "name": getattr(organizer, "display_name", None) or getattr(organizer, "name", ""),
            "url": site_url(organizer.get_absolute_url()),
        }
    return data
