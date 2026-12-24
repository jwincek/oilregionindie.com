"""Installing the site on a phone or computer."""

import tempfile

from django.contrib.staticfiles import finders
from django.test import SimpleTestCase, TestCase, override_settings
from django.urls import reverse
from PIL import Image
from wagtail.images import get_image_model
from wagtail.images.tests.utils import get_test_image_file

from apps.core.theming import DEFAULT_COLORS, discover_themes, theme_colors
from apps.creators.tests.helpers import make_user
from apps.pages.models import SiteBranding


class ManifestTest(TestCase):
    def manifest(self):
        r = self.client.get(reverse("web_manifest"))
        self.assertEqual(r["Content-Type"], "application/manifest+json")
        return r.json()

    def brand(self, **values):
        branding = SiteBranding.load()
        for name, value in values.items():
            setattr(branding, name, value)
        branding.save()

    def test_pages_link_to_it(self):
        r = self.client.get(reverse("events:listing"))
        self.assertContains(r, '<link rel="manifest" href="/manifest.webmanifest">')
        self.assertContains(r, f'<meta name="theme-color" content="{DEFAULT_COLORS["theme_color"]}">')

    def test_uses_the_hubs_name_and_theme(self):
        self.brand(site_name="Rust & Belt", active_theme="midnight")
        m = self.manifest()
        self.assertEqual((m["name"], m["display"], m["start_url"]), ("Rust & Belt", "standalone", "/"))
        self.assertEqual(m["theme_color"], "#1e293b")

    def test_default_icons_exist_at_the_stated_size(self):
        icons = self.manifest()["icons"]
        self.assertEqual({i["sizes"] for i in icons}, {"192x192", "512x512"})
        for icon in icons:
            path = finders.find(icon["src"].removeprefix("/static/"))
            self.assertIsNotNone(path, icon["src"])
            with Image.open(path) as image:
                self.assertEqual(f"{image.width}x{image.height}", icon["sizes"])

    def test_icon_from_site_branding(self):
        with tempfile.TemporaryDirectory() as media, override_settings(MEDIA_ROOT=media):
            for width, expected in ((900, ["192x192", "512x512"]), (300, ["192x192", "300x300"])):
                with self.subTest(width):
                    self.brand(app_icon=get_image_model().objects.create(
                        title="Icon", file=get_test_image_file(size=(width, width))))
                    icons = self.manifest()["icons"]
                    self.assertEqual([i["sizes"] for i in icons], expected)
                    self.assertTrue(all(i["src"].startswith("/media/images/") for i in icons))
            html = self.client.get(reverse("events:listing")).content.decode()
            self.assertNotIn("/static/favicon.ico", html)
            self.assertRegex(html, r'rel="apple-touch-icon" href="/media/images/')


class ThemeColorsTest(SimpleTestCase):
    def test_every_bundled_theme_has_valid_colors(self):
        for slug, meta in discover_themes().items():
            self.assertEqual(theme_colors(slug)["theme_color"], meta["theme_color"])

    def test_falls_back_for_a_missing_theme(self):
        self.assertEqual(theme_colors("no-such-theme"), DEFAULT_COLORS)


class GetAppPageTest(TestCase):
    def test_has_steps_for_every_device_and_the_calendar(self):
        # The script hides the others, so all of them must be in the page.
        r = self.client.get(reverse("get_app"))
        for text in ("Facebook, Instagram", "iPhone or iPad", "Android", "Computer", "/feeds/events.ics"):
            self.assertContains(r, text)
        self.assertContains(r, "js/get-app.js")

    def test_linked_from_the_footer_menu_and_welcome_page(self):
        link = f'href="{reverse("get_app")}"'
        self.assertContains(self.client.get(reverse("events:listing")), link, count=1)
        self.client.force_login(make_user())
        self.assertContains(self.client.get(reverse("events:listing")), link, count=3)
        self.assertContains(self.client.get(reverse("welcome")), link, count=4)
