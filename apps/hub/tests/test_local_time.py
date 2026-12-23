"""Dates people read are in the hub's time zone, not UTC."""

from datetime import datetime
from zoneinfo import ZoneInfo

from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from apps.events.tests.helpers import make_event


@override_settings(TIME_ZONE="America/New_York")
class LocalTimeTest(TestCase):
    def setUp(self):
        # 9 PM on the 10th here is already the 11th in UTC.
        self.year = timezone.localdate().year + 1
        make_event(title="Late Show", start_datetime=datetime(
            self.year, 3, 10, 21, 0, tzinfo=ZoneInfo("America/New_York"),
        ))

    def test_calendar_puts_an_evening_event_on_its_own_day(self):
        r = self.client.get(reverse("events:calendar"), {"year": self.year, "month": 3})
        days = [
            cell["day"] for week in r.context["calendar_weeks"]
            for cell in week if cell["events"]
        ]
        self.assertEqual(days, [10])

    def test_feed_gives_the_local_time(self):
        r = self.client.get("/feeds/events/")
        self.assertContains(r, "March 10 at 09:00 PM")
