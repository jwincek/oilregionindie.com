"""Lists stay quick, and complete, as a hub fills up."""

import re
from datetime import timedelta

from django.core.cache import cache
from django.db import connection
from django.test import TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from apps.community.models import CommunityPost
from apps.community.tests.test_opportunities import make_opportunity
from apps.core.models import AvailabilityType, ProfileAvailability
from apps.core.theming import invalidate_active_theme_cache
from apps.creators.models import Discipline
from apps.creators.tests.helpers import make_creator, make_user
from apps.events.tests.helpers import make_event
from apps.venues.tests.helpers import make_venue


@override_settings(SOFT_LAUNCH=True)
class LongListTest(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.discipline = Discipline.objects.create(name="Zither", slug="zither")
        cls.flag = AvailabilityType.objects.create(name="Free now", slug="free-now")

    def add(self, n):
        for _ in range(n):
            i = self.made = getattr(self, "made", 0) + 1
            user = make_user()
            creator = make_creator(user=user, display_name=f"Creator {i:02}", location="Franklin, PA")
            creator.disciplines.add(self.discipline)
            venue = make_venue(user=make_user(), name=f"Venue {i:02}")
            ProfileAvailability.objects.create(creator=creator, availability_type=self.flag)
            ProfileAvailability.objects.create(venue=venue, availability_type=self.flag)
            make_event(created_by=user, title=f"Soon {i:02}", venue=venue)
            make_event(
                created_by=user, title=f"Gone {i:02}", venue=venue,
                start_datetime=timezone.now() - timedelta(days=9),
            )
            post = CommunityPost.objects.create(author=user, title=f"Post {i:02}", body="Hello")
            CommunityPost.objects.create(author=user, parent=post, body="Hi")
            make_opportunity(posted_by=user, title=f"Call {i:02}")

    def queries(self, path):
        cache.clear()
        invalidate_active_theme_cache()  # it would expire partway through a slow run
        with CaptureQueriesContext(connection, ) as captured:
            self.assertEqual(self.client.get(path).status_code, 200)
        return len(captured)

    def test_more_items_do_not_need_more_queries(self):
        paths = ["/creators/", "/venues/", "/events/", "/events/past/", "/community/", "/opportunities/", "/map/", "/search/?q=Creator"]
        self.add(2)
        for path in paths:
            self.client.get(path)
        before = {path: self.queries(path) for path in paths}
        self.add(4)
        for path in paths:
            with self.subTest(path):
                self.assertLessEqual(self.queries(path), before[path])

    def test_every_item_is_on_exactly_one_page(self):
        self.add(26)
        for path, name in (
            ("/creators/", "Creator"), ("/venues/", "Venue"), ("/events/", "Soon"),
            ("/events/past/", "Gone"), ("/community/", "Post"), ("/opportunities/", "Call"),
        ):
            with self.subTest(path):
                found = []
                for page in (1, 2):
                    html = self.client.get(path, {"page": page}).content.decode()
                    self.assertIn(f"Page {page} of 2", html)
                    cards = re.findall(r"<h2[^>]*>(.*?)</h2>", html, re.S)
                    found += re.findall(rf"{name} \d\d", " ".join(cards))
                self.assertEqual(sorted(found), [f"{name} {i:02}" for i in range(1, 27)])

    def test_page_links_keep_the_filters(self):
        self.add(26)
        r = self.client.get("/creators/?location=franklin&page=2")
        self.assertContains(r, "26 creators")
        self.assertContains(r, 'href="/creators/?location=franklin&amp;page=1"')
        # Taking a filter off starts again from the first page.
        self.assertContains(r, 'href="/creators/"')

    def test_odd_page_numbers(self):
        self.add(1)
        for page in ("0", "-1", "999", "two", ""):
            with self.subTest(page):
                self.assertContains(self.client.get("/events/", {"page": page}), "Soon 01")
