"""An event stays listed until it ends, not just until it starts."""

from datetime import timedelta

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone
from wagtail.models import Site

from apps.core.models import Address, UserProfile
from apps.events.models import Event, EventSlot
from apps.events.tests.helpers import make_creator, make_event, make_user, make_venue
from apps.hub.digest import compile_digest
from apps.hub.sitemaps import EventSitemap
from apps.pages.models import HomePage


class RunningEventTest(TestCase):
    def setUp(self):
        self.now = timezone.now()
        self.venue = make_venue(address=Address.objects.create(
            city="Oil City", state="PA", latitude=41.43, longitude=-79.7))
        self.creator = make_creator()
        self.exhibit = self.event("Exhibit", -10, 20)
        self.ended = self.event("Finished", -10, -5)
        self.open_ended = self.event("No end", -10, None)
        self.later = self.event("Later", 10, None)

    def event(self, title, start, end, **kwargs):
        event = make_event(
            title=title, start_datetime=self.now + timedelta(days=start),
            end_datetime=end and self.now + timedelta(days=end),
            **{"venue": self.venue, **kwargs})
        EventSlot.objects.create(event=event, creator=self.creator, status="confirmed")
        return event

    def assertListed(self, url, coming=True):
        page = self.client.get(url)
        for title, listed in [("Exhibit", coming), ("Later", coming),
                              ("Finished", not coming), ("No end", not coming)]:
            with self.subTest(url=url, title=title):
                (self.assertContains if listed else self.assertNotContains)(page, title)
        return page

    def test_it_is_in_every_upcoming_list(self):
        for name in ("events:listing", "events_feed", "map"):
            self.assertContains(self.assertListed(reverse(name)), "On now, until")
        for profile, kind in ((self.venue, "venues"), (self.creator, "creators")):
            self.assertListed(profile.get_absolute_url())
            self.assertListed(reverse(f"{kind}:profile_events", args=[profile.slug]))
        self.assertEqual({e.title for e in EventSitemap().items()}, {"Exhibit", "Later"})

    def test_it_is_in_no_past_list(self):
        self.assertListed(reverse("events:past"), coming=False)
        for profile, kind in ((self.venue, "venues"), (self.creator, "creators")):
            self.assertListed(
                reverse(f"{kind}:profile_events", args=[profile.slug]) + "?show=past", coming=False)

    def test_search_finds_it(self):
        self.assertContains(self.client.get("/search/?q=Exhibit"), self.exhibit.get_absolute_url())
        self.assertContains(self.client.get("/events/?q=Exhibit"), self.exhibit.get_absolute_url())
        self.assertNotContains(self.client.get("/events/?q=Finished"), self.ended.get_absolute_url())

    def test_an_event_elsewhere_keeps_its_own_pin(self):
        self.event("Street art", -2, 3, venue=None, location_name="Seneca Street",
                   location_address=self.venue.address)
        self.assertContains(self.client.get(reverse("map")), "Street art")

    def test_the_home_page_keeps_room_for_new_events(self):
        for number in range(5):
            self.event(f"Long {number}", -3, 30 + number)
        home = HomePage.objects.first() or Site.objects.get().root_page.add_child(instance=HomePage(title="Home"))
        request = self.client.get("/events/").wsgi_request
        titles = [e.title for e in home.get_context(request)["upcoming_events"]]
        self.assertEqual(titles, ["Exhibit", "Long 0", "Later"])

    def test_the_digest_mentions_it_once(self):
        reader = UserProfile.objects.get(user=make_user())
        reader.followed_venues.add(self.venue)
        week = compile_digest(reader, self.now - timedelta(days=7))
        self.assertIn(self.exhibit, week["new_events"])
        Event.objects.update(created_at=self.now - timedelta(days=9))
        next_week = compile_digest(reader, self.now - timedelta(days=7))
        self.assertEqual(list(next_week["upcoming_events"]), [self.later])

    def test_the_label(self):
        self.assertRegex(self.exhibit.on_now, r"^On now, until \w+, \w+ \d+")
        for event in (self.ended, self.open_ended, self.later):
            self.assertEqual(event.on_now, "")
        self.exhibit.status = Event.Status.CANCELLED
        self.assertEqual(self.exhibit.on_now, "")

    def test_the_page_shows_both_dates(self):
        self.assertContains(self.client.get(self.exhibit.get_absolute_url()), "<p class=\"text-ink-800\">to ")
        self.assertNotContains(self.client.get(self.later.get_absolute_url()), "<p class=\"text-ink-800\">to ")

    def test_saving_one_under_way_gives_no_warning_about_the_past(self):
        self.client.force_login(self.exhibit.created_by)
        times = {name: timezone.localtime(value).strftime("%Y-%m-%dT%H:%M") for name, value in [
            ("start_datetime", self.now - timedelta(days=1)), ("end_datetime", self.now + timedelta(days=9))]}
        page = self.client.post(reverse("events:create"), {
            "title": "Gallery show", "event_type": "concert", "is_free": "on", "is_published": "on", **times,
        }, follow=True)
        self.assertContains(page, "Gallery show")
        self.assertNotContains(page, "has passed")
