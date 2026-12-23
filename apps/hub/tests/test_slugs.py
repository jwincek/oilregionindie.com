"""Titles that make an awkward slug must still give a page people can open."""

from django.test import TestCase
from django.urls import get_resolver, reverse

from apps.commerce.tests.helpers import make_group, make_product
from apps.creators.models import CreatorProfile, Genre
from apps.creators.tests.helpers import make_creator, make_user
from apps.events.models import Event, EventSeries
from apps.events.tests.helpers import make_event
from apps.venues.models import VenueProfile
from apps.venues.tests.helpers import make_venue

SYMBOLS = "★★★"
JAPANESE = "ライブ!"


class BlankSlugTest(TestCase):
    def test_pages_survive_titles_without_latin_letters(self):
        event = make_event(title=JAPANESE)
        creator = make_creator(display_name=SYMBOLS)
        venue = make_venue(name=JAPANESE)
        product = make_product(creator=creator, title=SYMBOLS)
        for url in (
            reverse("events:listing"), reverse("events:calendar"),
            reverse("creators:directory"), reverse("venues:directory"),
            reverse("map"), "/feeds/events/", "/sitemap.xml",
            event.get_absolute_url(), creator.get_absolute_url(),
            venue.get_absolute_url(), product.get_absolute_url(),
        ):
            with self.subTest(url):
                self.assertEqual(self.client.get(url).status_code, 200)

    def test_every_kind_gets_a_slug(self):
        creator = make_creator()
        for item in (
            EventSeries.objects.create(title=SYMBOLS, created_by=make_user()),
            make_group(creator=creator, title=SYMBOLS),
            Genre.objects.create(name=SYMBOLS),
        ):
            with self.subTest(item):
                self.assertTrue(item.slug)


class SlugLimitsTest(TestCase):
    def test_long_duplicate_titles_fit_the_column(self):
        first, second = make_event(title="a" * 255), make_event(title="a" * 255)
        self.assertEqual(len(first.slug), 255)
        self.assertLessEqual(len(second.slug), 255)
        self.assertNotEqual(first.slug, second.slug)

    def test_long_taxonomy_name_fits_the_column(self):
        self.assertLessEqual(len(Genre.objects.create(name="b" * 100).slug), 50)

    def test_similar_names_get_different_slugs(self):
        self.assertEqual(make_event(title="Open Mic").slug, "open-mic")
        self.assertEqual(make_event(title="Open Mic!").slug, "open-mic-1")


class ReservedSlugTest(TestCase):
    def test_names_that_match_our_own_pages_still_work(self):
        for item in (
            make_event(title="Past"), make_event(title="Calendar"),
            make_creator(display_name="Media"), make_creator(display_name="Setup"),
            make_venue(name="Setup"),
        ):
            with self.subTest(item):
                r = self.client.get(item.get_absolute_url())
                self.assertEqual(r.status_code, 200)
                self.assertContains(r, str(item))

    def test_reserved_lists_match_the_routes(self):
        """A new page under /events/ and so on must be added to the list."""
        for prefix, model in (
            ("creators/", CreatorProfile), ("venues/", VenueProfile), ("events/", Event),
        ):
            included = next(
                p for p in get_resolver().url_patterns if str(p.pattern) == prefix
            )
            words = {str(p.pattern).split("/")[0] for p in included.url_patterns}
            words = {w for w in words if w and "<" not in w}
            with self.subTest(prefix):
                self.assertEqual(words, set(model.RESERVED_SLUGS))
