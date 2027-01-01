"""Who can come to an event, and who can join the hub."""

from django.test import TestCase

from apps.creators.tests.helpers import make_creator, make_user
from apps.events.duplication import COPIED_FIELDS
from apps.events.models import Event, EventSlot
from apps.events.seo import event_ld
from apps.venues.tests.helpers import make_venue

from .helpers import make_event


class AgesTest(TestCase):
    def test_shown_wherever_the_event_is_listed(self):
        venue, creator = make_venue(), make_creator()
        event = make_event(venue=venue, ages="21")
        EventSlot.objects.create(event=event, creator=creator, status=EventSlot.Status.CONFIRMED)
        for url in (event.get_absolute_url(), "/events/", venue.get_absolute_url(),
                    creator.get_absolute_url(), "/feeds/events/"):
            with self.subTest(url=url):
                self.assertContains(self.client.get(url), "21+")

    def test_nothing_is_claimed_when_it_is_not_stated(self):
        event = make_event()
        page = self.client.get(event.get_absolute_url())
        for text in ("Not stated", "All ages", "18+", "21+"):
            self.assertNotContains(page, text)
        self.assertNotIn("typicalAgeRange", event_ld(event))

    def test_search_engines_are_told_about_limits(self):
        self.assertEqual(event_ld(make_event(ages="18"))["typicalAgeRange"], "18-")
        self.assertNotIn("typicalAgeRange", event_ld(make_event(ages="all")))

    def test_chosen_when_creating_and_optional(self):
        self.client.force_login(make_user())
        data = {"title": "Late show", "event_type": "concert", "start_datetime": "2030-09-01T21:00", "is_free": "on"}
        self.assertContains(self.client.get("/events/create/"), "Not stated")
        self.client.post("/events/create/", {**data, "ages": "18"})
        self.client.post("/events/create/", {**data, "title": "Quiet show", "ages": ""})
        self.assertEqual(Event.objects.get(title="Late show").ages, "18")
        self.assertEqual(Event.objects.get(title="Quiet show").ages, "")

    def test_copied_to_a_duplicate(self):
        self.assertIn("ages", COPIED_FIELDS)


class SignupAgeTest(TestCase):
    def test_signup_says_the_minimum_age(self):
        self.assertContains(self.client.get("/accounts/signup/"), "at least 13")
