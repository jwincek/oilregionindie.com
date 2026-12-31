"""The sample data that newcomers start with."""
from unittest import mock

from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse

from apps.creators.models import CreatorProfile, CreatorSocialLink, MediaItem
from apps.events.models import Event


class SampleDataTest(TestCase):
    @classmethod
    def setUpTestData(cls):
        module = "apps.creators.management.commands.seed_data"
        with mock.patch(f"{module}.geocode_address", return_value=False), \
             mock.patch(f"{module}.sleep_seconds"):
            for _ in range(2):  # a second run must not fail or add copies
                call_command("seed_data", "--full", verbosity=0, stdout=mock.Mock())

    def test_pages_show_the_samples(self):
        self.assertEqual(CreatorProfile.objects.count(), 9)
        self.assertTrue(Event.objects.filter(is_published=True).exists())
        for path in ("/", "/creators/", "/venues/", "/events/", "/about/", "/help/", "/terms/"):
            with self.subTest(path=path):
                self.assertEqual(self.client.get(path).status_code, 200)

    def test_samples_never_link_to_real_accounts(self):
        links = CreatorSocialLink.objects.values_list("url", flat=True)
        self.assertTrue(links)
        for url in links:
            with self.subTest(url=url):
                self.assertTrue(url.startswith("https://example.com/"))
        self.assertFalse(MediaItem.objects.exclude(embed_url="").exists())

    @override_settings(TURNSTILE_SITE_KEY="", TURNSTILE_SECRET_KEY="")
    def test_sample_accounts_can_sign_in(self):
        for name in ("alice", "venue_belize", "eve"):
            with self.subTest(name=name):
                self.client.logout()
                r = self.client.post(reverse("account_login"), {
                    "login": f"{name}@oilregion-demo.example", "password": "testpass123",
                })
                self.assertNotIn("confirm-email", r.url)
                self.assertIn("_auth_user_id", self.client.session)
