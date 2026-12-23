"""Site branding on every page: icons, sharing image, logo, and tagline."""

import re
import tempfile

from django.contrib.staticfiles import finders
from django.test import TestCase, override_settings
from django.urls import reverse
from wagtail.images import get_image_model
from wagtail.images.tests.utils import get_test_image_file

from apps.pages.models import SiteBranding


@override_settings(WAGTAILADMIN_BASE_URL="https://hub.test")
class SharingImageTest(TestCase):
    def page(self):
        return self.client.get(reverse("events:listing")).content.decode()

    def sharing_image(self):
        return re.search(r'property="og:image" content="([^"]*)"', self.page())[1]

    def test_linked_static_images_exist(self):
        paths = re.findall(
            r'(?:href|content)="[^"]*/static/([^"]+\.(?:ico|png|svg))"', self.page())
        self.assertGreaterEqual(len(paths), 4)
        for path in paths:
            with self.subTest(path):
                self.assertIsNotNone(finders.find(path))

    def test_default_sharing_image(self):
        self.assertEqual(self.sharing_image(), "https://hub.test/static/og-image.png")

    def test_sharing_image_from_site_branding(self):
        with tempfile.TemporaryDirectory() as media, override_settings(MEDIA_ROOT=media):
            branding = SiteBranding.load()
            branding.og_image = get_image_model().objects.create(
                title="Share", file=get_test_image_file(size=(1600, 900)))
            branding.save()
            url = self.sharing_image()
            self.assertRegex(url, r"^https://hub\.test/media/images/.+\.jpg$")
            rendition = branding.og_image.renditions.get()
            self.assertEqual((rendition.width, rendition.height), (1200, 630))


class LogoAndTaglineTest(TestCase):
    def page(self, name="events:listing"):
        return self.client.get(reverse(name)).content.decode()

    def brand(self, **values):
        branding = SiteBranding.load()
        for name, value in values.items():
            setattr(branding, name, value)
        branding.save()

    def description(self, html, attribute):
        return re.search(rf'{attribute}="[a-z:]*description" content="([^"]*)"', html)[1]

    def home_link(self):
        nav = self.page().split("<nav", 1)[1]
        return re.search(r'<a href="/"[^>]*>(.*?)</a>', nav, re.S)[1].strip()

    def test_tagline_describes_the_site(self):
        self.brand(tagline='Rivers & "makers"')
        html = self.page()
        for attribute in ("name", "property"):
            self.assertEqual(
                self.description(html, attribute), "Rivers &amp; &quot;makers&quot;")

    def test_page_with_its_own_description_keeps_it(self):
        self.brand(tagline="River towns")
        self.assertIn("Browse venues", self.description(self.page("venues:directory"), "name"))

    def test_without_a_tagline_there_is_still_a_description(self):
        self.brand(tagline="")
        self.assertIn("independent musicians", self.description(self.page(), "name"))

    def test_site_name_shows_without_a_logo(self):
        self.brand(site_name="River Hub")
        self.assertEqual(self.home_link(), "River Hub")

    def test_logo_replaces_the_site_name(self):
        with tempfile.TemporaryDirectory() as media, override_settings(MEDIA_ROOT=media):
            self.brand(site_name="River Hub", logo=get_image_model().objects.create(
                title="Logo", file=get_test_image_file(size=(800, 200))))
            link = self.home_link()
            self.assertRegex(link, r'^<img src="/media/images/[^"]+" width="320" height="80"')
            self.assertIn('alt="River Hub"', link)
