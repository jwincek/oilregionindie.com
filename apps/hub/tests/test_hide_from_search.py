from django.test import TestCase, override_settings


class HideFromSearchTest(TestCase):
    pages = ("/events/", "/no-such-page/", "/sitemap.xml", "/manifest.webmanifest")

    def test_off_by_default(self):
        self.assertNotIn("X-Robots-Tag", self.client.get("/events/"))
        self.assertIn("Sitemap:", self.client.get("/robots.txt").content.decode())

    @override_settings(HIDE_FROM_SEARCH=True)
    def test_every_response_asks_not_to_be_listed(self):
        for page in self.pages:
            with self.subTest(page):
                self.assertIn("noindex", self.client.get(page)["X-Robots-Tag"])

    @override_settings(HIDE_FROM_SEARCH=True)
    def test_crawlers_may_still_load_pages_to_see_that(self):
        robots = self.client.get("/robots.txt").content.decode()
        self.assertNotIn("Disallow", robots)
        self.assertNotIn("Sitemap", robots)
