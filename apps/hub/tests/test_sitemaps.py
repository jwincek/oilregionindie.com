"""
Tests for /sitemap.xml — which creators, venues, and events are listed.
"""

from datetime import timedelta

from django.test import override_settings, TestCase
from django.urls import reverse
from django.utils import timezone

from apps.creators.tests.helpers import make_creator
from apps.events.tests.helpers import make_event, make_past_event
from apps.venues.tests.helpers import make_venue


class SitemapTest(TestCase):
    def _get(self):
        resp = self.client.get(reverse("django.contrib.sitemaps.views.sitemap"))
        self.assertEqual(resp.status_code, 200)
        return resp.content.decode()

    def assertListed(self, obj):
        self.assertIn(f"{obj.get_absolute_url()}</loc>", self._get())

    def assertNotListed(self, obj):
        self.assertNotIn(f"{obj.get_absolute_url()}</loc>", self._get())

    def test_lists_published_creator(self):
        self.assertListed(make_creator())

    def test_omits_draft_creator(self):
        self.assertNotListed(make_creator(publish_status="draft"))

    def test_lists_published_venue(self):
        self.assertListed(make_venue())

    def test_omits_draft_venue(self):
        self.assertNotListed(make_venue(publish_status="draft"))

    def test_lists_upcoming_published_event(self):
        self.assertListed(make_event(start_datetime=timezone.now() + timedelta(days=3)))

    def test_omits_past_event(self):
        self.assertNotListed(make_past_event())

    def test_omits_unpublished_event(self):
        self.assertNotListed(make_event(
            start_datetime=timezone.now() + timedelta(days=3), is_published=False,
        ))


class RobotsTest(TestCase):
    @override_settings(WAGTAILADMIN_BASE_URL="https://hub.example.com/")
    def test_names_the_sitemap_by_full_address(self):
        r = self.client.get("/robots.txt")
        self.assertEqual(r["Content-Type"], "text/plain")
        self.assertIn("Sitemap: https://hub.example.com/sitemap.xml\n", r.content.decode())
