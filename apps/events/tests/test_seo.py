"""
schema.org structured data for events.
"""

from django.test import TestCase

from apps.events.models import Event
from apps.events.seo import event_ld
from apps.venues.tests.helpers import make_venue

from .helpers import make_event


class EventStructuredDataTest(TestCase):
    def test_concert_is_music_event_with_offer_and_location(self):
        venue = make_venue(name="Belize's")
        venue.address.latitude, venue.address.longitude = 41.4347, -79.7088
        venue.address.save()
        event = make_event(
            title="Friday Show", venue=venue, event_type="concert",
            is_free=False, ticket_price_cents=500,
        )
        d = event_ld(event)
        self.assertEqual(d["@type"], "MusicEvent")
        self.assertEqual(d["location"]["@type"], "Place")
        self.assertIn("geo", d["location"])
        self.assertEqual(d["offers"]["price"], "5.00")
        self.assertEqual(d["offers"]["priceCurrency"], "USD")

    def test_cancelled_status_maps_to_schema(self):
        event = make_event(status=Event.Status.CANCELLED)
        self.assertEqual(event_ld(event)["eventStatus"], "https://schema.org/EventCancelled")

    def test_free_event_is_accessible_for_free(self):
        self.assertTrue(event_ld(make_event(is_free=True)).get("isAccessibleForFree"))
