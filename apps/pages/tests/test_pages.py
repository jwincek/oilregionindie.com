"""The blog list, the home page's featured profiles, and switching themes."""

from unittest import mock

from django.contrib.auth.models import AnonymousUser
from django.template.loader import render_to_string
from django.test import RequestFactory, TestCase
from django.utils import timezone
from wagtail.models import Page

from apps.core import theming
from apps.creators.tests.helpers import make_creator, make_user
from apps.events.tests.helpers import make_event
from apps.pages.models import BlogIndexPage, BlogPost, HomePage, SiteBranding


class PagesTest(TestCase):
    def setUp(self):
        self.home = HomePage.objects.first()
        if self.home is None:
            self.home = Page.objects.get(depth=1).add_child(instance=HomePage(title="Home", slug="home-test"))

    def context(self, cms_page, **params):
        return cms_page.get_context(RequestFactory().get("/", params))

    def test_blog_is_split_into_pages(self):
        blog = self.home.add_child(instance=BlogIndexPage(title="Blog", slug="blog-test"))
        for n in range(23):
            blog.add_child(instance=BlogPost(
                title=f"Post {n}", first_published_at=timezone.now(), body=[]))
        self.assertEqual(len(self.context(blog)["posts"]), 20)
        self.assertEqual(len(self.context(blog, page="2")["posts"]), 3)

    def test_unpublished_profile_is_not_featured(self):
        creator = make_creator(user=make_user())
        self.home.featured_creators.create(creator=creator)
        self.assertEqual(len(self.context(self.home)["featured_creators"]), 1)
        creator.publish_status = "pending"
        creator.save()
        self.assertEqual(len(self.context(self.home)["featured_creators"]), 0)

    def test_events_come_first_and_say_where_they_are(self):
        creator = make_creator(user=make_user())
        self.home.featured_creators.create(creator=creator)
        make_event(title="Porch Songs", location_name="Town Park")
        request = RequestFactory().get("/")
        request.user, request.htmx = AnonymousUser(), False
        html = render_to_string("pages/home_page.html", self.home.get_context(request), request=request)
        self.assertLess(html.index("Porch Songs"), html.index("Featured Creators"))
        self.assertIn("Town Park", html)


class ThemeSwitchTest(TestCase):
    def test_other_processes_notice_the_new_theme(self):
        """They get no signal, so update() stands in for a save elsewhere."""
        SiteBranding.load()
        theming.invalidate_active_theme_cache()
        self.addCleanup(theming.invalidate_active_theme_cache)
        self.assertEqual(theming.get_active_theme(), "default")
        SiteBranding.objects.update(active_theme="midnight")
        later = theming.time.monotonic() + theming.ACTIVE_THEME_SECONDS + 1
        with mock.patch("apps.core.theming.time.monotonic", return_value=later):
            self.assertEqual(theming.get_active_theme(), "midnight")
