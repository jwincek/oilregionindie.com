"""
schema.org structured data for venues.
"""

from django.test import TestCase

from apps.core.models import SocialPlatform
from apps.venues.models import VenueSocialLink
from apps.venues.seo import venue_ld

from .helpers import make_venue


class VenueStructuredDataTest(TestCase):
    def test_music_venue_type_and_geo(self):
        venue = make_venue(name="Belize's", venue_type="bar")
        venue.address.latitude, venue.address.longitude = 41.4347, -79.7088
        venue.address.save()
        d = venue_ld(venue)
        self.assertEqual(d["@type"], "MusicVenue")
        self.assertEqual(d["geo"]["latitude"], 41.4347)
        self.assertEqual(d["address"]["@type"], "PostalAddress")

    def test_venue_type_maps_to_schema_type(self):
        self.assertEqual(venue_ld(make_venue(venue_type="gallery"))["@type"], "ArtGallery")
        self.assertEqual(venue_ld(make_venue(venue_type="cafe"))["@type"], "CafeOrCoffeeShop")

    def test_same_as_includes_website_and_social_links(self):
        venue = make_venue(name="Linked Venue", website="https://belizes.example")
        VenueSocialLink.objects.create(
            venue=venue, platform=SocialPlatform.GOOGLE_BUSINESS,
            url="https://maps.google.com/?cid=123",
        )
        VenueSocialLink.objects.create(
            venue=venue, platform=SocialPlatform.INSTAGRAM, url="https://instagram.com/belizes",
        )
        same = venue_ld(venue)["sameAs"]
        self.assertIn("https://belizes.example", same)
        self.assertIn("https://maps.google.com/?cid=123", same)
        self.assertIn("https://instagram.com/belizes", same)
