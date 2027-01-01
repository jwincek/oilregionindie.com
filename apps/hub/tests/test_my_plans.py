"""A fan can find their way back to the events they chose and the people they follow."""

from datetime import datetime, timedelta

from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from apps.core.theming import invalidate_active_theme_cache
from apps.creators.tests.helpers import make_creator, make_user
from apps.events.models import Event, EventRSVP
from apps.events.periods import happening_in
from apps.events.tests.helpers import make_event, make_event_slot, make_past_event
from apps.venues.tests.helpers import make_venue


class MyPlansTest(TestCase):
    def setUp(self):
        self.fan = make_user()
        self.client.force_login(self.fan)

    def answer(self, event, status="going", user=None):
        EventRSVP.objects.create(event=event, user=user or self.fan, status=status)

    def titles(self, key):
        return [event.title for event in self.client.get("/my-plans/").context[key]]

    def test_needs_an_account(self):
        self.client.logout()
        for path in ("/my-plans/", "/my-plans/following/"):
            self.assertRedirects(self.client.get(path), f"/accounts/login/?next={path}")

    def test_lists_only_my_coming_public_events(self):
        self.answer(make_event(title="Mine"))
        self.answer(make_event(title="Maybe"), "interested")
        self.answer(make_event(title="Hidden", is_published=False))
        self.answer(make_past_event(title="Over"))
        other = make_event(title="Someone else's")
        self.answer(other, user=make_user())
        self.assertCountEqual(self.titles("plans"), ["Mine", "Maybe"])
        r = self.client.get("/my-plans/")
        self.assertContains(r, ">Going<")
        self.assertContains(r, ">Interested<")

    def test_a_cancelled_event_stays_and_says_so(self):
        self.answer(make_event(title="Off", status=Event.Status.CANCELLED))
        self.assertContains(self.client.get("/my-plans/"), "Cancelled")

    def test_suggests_events_from_followed_pages(self):
        band, hidden, venue = make_creator(), make_creator(publish_status="draft"), make_venue()
        self.fan.profile.followed_creators.add(band, hidden)
        self.fan.profile.followed_venues.add(venue)
        both = make_event(title="Both", venue=venue)
        make_event_slot(both, band)
        make_event_slot(make_event(title="Band"), band)
        make_event_slot(make_event(title="Unconfirmed"), band, status="invited")
        make_event_slot(make_event(title="Hidden band"), hidden)
        make_event(title="Cancelled", venue=venue, status=Event.Status.CANCELLED)
        make_event(title="Unrelated")
        self.answer(make_event(title="Chosen", venue=venue))
        self.assertCountEqual(self.titles("suggested"), ["Both", "Band"])

    def test_following_lists_public_pages_by_name_with_a_way_to_unfollow(self):
        band = make_creator(display_name="Zebra Band")
        venue = make_venue(name="Apple Hall")
        draft = make_creator(display_name="Draft Act", publish_status="draft")
        self.fan.profile.followed_creators.add(band, draft)
        self.fan.profile.followed_venues.add(venue)
        r = self.client.get("/my-plans/following/")
        self.assertEqual([str(row["page"]) for row in r.context["rows"]], ["Apple Hall", "Zebra Band"])
        self.assertContains(r, reverse("follow_creator", args=[band.slug]))
        self.assertContains(r, reverse("follow_venue", args=[venue.slug]))

    def test_empty_pages_say_what_to_do(self):
        self.assertContains(self.client.get("/my-plans/"), "No plans yet")
        self.assertContains(self.client.get("/my-plans/following/"), "following anyone yet")

    def test_linked_from_the_menu_my_events_and_an_answer(self):
        self.assertContains(self.client.get("/events/my-events/"), "Events you're going to are in")
        event = make_event()
        self.assertNotContains(self.client.get(event.get_absolute_url()), "See My Plans")
        self.answer(event)
        self.assertContains(self.client.get(event.get_absolute_url()), "See My Plans")

    def test_more_items_do_not_need_more_queries(self):
        def add(n):
            for _ in range(n):
                venue, band = make_venue(user=make_user()), make_creator()
                self.fan.profile.followed_venues.add(venue)
                self.fan.profile.followed_creators.add(band)
                self.answer(make_event(venue=venue))
                make_event(venue=venue)

        counts = []
        add(1)
        for path in ("/my-plans/", "/my-plans/following/"):
            self.client.get(path)
        for _ in range(2):
            for path in ("/my-plans/", "/my-plans/following/"):
                invalidate_active_theme_cache()  # it would expire partway through a slow run
                with CaptureQueriesContext(connection) as captured:
                    self.client.get(path)
                counts.append(len(captured))
            add(3)
        self.assertLessEqual(counts[2], counts[0])
        self.assertLessEqual(counts[3], counts[1])


class PeriodTest(TestCase):
    def found(self, period, now):
        return set(Event.objects.filter(happening_in(period, now)).values_list("title", flat=True))

    def at(self, day, hour):
        return timezone.make_aware(datetime(2027, 3, day, hour))

    def test_which_events_each_period_holds(self):
        # 12 March 2027 is a Friday; the clocks go forward on the 14th.
        for title, day, hour, end in (
            ("Friday lunch", 12, 12, None), ("Friday night", 12, 20, None), ("Sunday late", 14, 23, None),
            ("Monday", 15, 0, None), ("Next Friday", 19, 20, None), ("Exhibit", 1, 10, self.at(31, 17)),
            ("Ended Thursday", 9, 10, self.at(11, 17)),
        ):
            make_event(title=title, start_datetime=self.at(day, hour), end_datetime=end)
        weekend = {"Friday night", "Sunday late", "Exhibit"}
        for day in (8, 12, 13, 14):  # from Monday until the weekend itself is over
            with self.subTest(day):
                self.assertEqual(self.found("weekend", self.at(day, 9)), weekend)
        self.assertEqual(self.found("weekend", self.at(15, 9)), {"Next Friday", "Exhibit"})
        self.assertEqual(self.found("today", self.at(12, 23)), {"Friday lunch", "Friday night", "Exhibit"})
        self.assertEqual(
            self.found("week", self.at(12, 9)), {"Friday lunch", "Friday night", "Sunday late", "Monday", "Exhibit"})

    def test_the_list_can_be_limited_and_keeps_other_filters(self):
        make_event(title="Soon", start_datetime=timezone.now() + timedelta(days=2))
        make_event(title="Later", start_datetime=timezone.now() + timedelta(days=20))
        r = self.client.get("/events/?when=week&type=concert")
        self.assertContains(r, "Soon")
        self.assertNotContains(r, "Later")
        self.assertContains(r, 'href="/events/?type=concert&amp;when=today"')
        self.assertContains(r, 'href="/events/?type=concert"')
        self.assertContains(r, '<input type="hidden" name="when" value="week">')
        self.assertContains(self.client.get("/events/?when=nonsense"), "Later")

    def test_an_empty_period_offers_everything(self):
        make_event(title="Later", start_datetime=timezone.now() + timedelta(days=20))
        r = self.client.get("/events/?when=week")
        self.assertContains(r, "Nothing found for the next 7 days")
        self.assertContains(r, "See all upcoming events")


class FanWelcomeTest(TestCase):
    def test_finding_events_comes_first(self):
        self.client.force_login(make_user())
        html = self.client.get(reverse("welcome")).content.decode()
        self.assertLess(html.index("Find something to do"), html.index("<!-- Creator profile -->"))
