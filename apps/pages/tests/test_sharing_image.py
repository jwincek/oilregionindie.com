"""Images every page links to: tab icons and the default sharing image."""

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
