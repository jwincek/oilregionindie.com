"""The calendar of all upcoming events that people subscribe to."""

from datetime import timedelta

from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from apps.events.models import Event
from apps.events.tests.helpers import make_event
from apps.pages.models import SiteBranding


@override_settings(WAGTAILADMIN_BASE_URL="https://hub.example")
class EventsCalendarTest(TestCase):
    def feed(self):
        r = self.client.get(reverse("events_calendar"))
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r["Content-Type"], "text/calendar; charset=utf-8")
        return r.content.decode()

    def test_one_calendar_with_every_event(self):
        make_event(title="First Show")
        make_event(title="Second Show")
        text = self.feed()
        self.assertEqual(text.count("BEGIN:VCALENDAR"), 1)
        self.assertEqual(text.count("BEGIN:VEVENT"), 2)
        self.assertIn("URL:https://hub.example/events/first-show/", text)

    def test_valid_when_empty(self):
        self.assertNotIn("VEVENT", self.feed())

    def test_drafts_and_old_events_are_left_out(self):
        now = timezone.now()
        make_event(title="Draft", is_published=False)
        make_event(title="Last Year", start_datetime=now - timedelta(days=300))
        make_event(title="Last Week", start_datetime=now - timedelta(days=7))
        text = self.feed()
        self.assertNotIn("Draft", text)
        self.assertNotIn("Last Year", text)
        self.assertIn("Last Week", text)

    def test_cancelled_and_postponed_stay_and_say_so(self):
        make_event(title="Gig", status=Event.Status.CANCELLED)
        make_event(title="Fair", status=Event.Status.POSTPONED)
        text = self.feed()
        self.assertIn("SUMMARY:Cancelled: Gig", text)
        self.assertIn("SUMMARY:Postponed: Fair", text)

    def test_named_after_the_hub(self):
        branding = SiteBranding.load()
        branding.site_name = "Rust, Belt Arts"
        branding.save()
        self.assertIn("X-WR-CALNAME:Rust\\, Belt Arts events", self.feed())

    def test_same_event_as_the_single_download(self):
        event = make_event()
        self.assertIn(f"UID:{event.pk}@oilregion", self.feed())
        self.assertIn(f"UID:{event.pk}@oilregion", event.to_ics())

    def test_long_lines_are_folded_and_can_be_rejoined(self):
        title = "Café ★ " * 20
        make_event(title=title)
        text = self.feed()
        self.assertTrue(all(len(line.encode()) <= 75 for line in text.split("\r\n")))
        self.assertIn(f"SUMMARY:{title}", text.replace("\r\n ", ""))

    def test_number_of_queries_does_not_grow(self):
        def count():
            from django.db import connection
            from django.test.utils import CaptureQueriesContext
            with CaptureQueriesContext(connection) as queries:
                self.feed()
            return len(queries)

        make_event()
        self.feed()
        before = count()
        for _ in range(3):
            make_event()
        self.assertEqual(count(), before)

    def test_events_pages_offer_it(self):
        for name in ("events:listing", "events:calendar"):
            r = self.client.get(reverse(name))
            self.assertContains(r, "webcal://testserver/feeds/events.ics")
            self.assertContains(r, "cid=webcal://testserver/feeds/events.ics")
