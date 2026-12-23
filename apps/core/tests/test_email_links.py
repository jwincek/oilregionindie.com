"""
Links in the admin emails sent from apps.core.views: an email has no
current site, so every link needs the full address.
"""

from django.core import mail
from django.test import TestCase, override_settings
from django.urls import reverse

from apps.creators.models import CreatorProfile
from apps.creators.tests.helpers import make_creator, make_user


@override_settings(
    ADMINS=[("Admin", "admin@example.com")],
    EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
    WAGTAILADMIN_BASE_URL="https://hub.test",
)
class AdminEmailLinksTest(TestCase):
    def setUp(self):
        self.client.force_login(make_user())
        self.creator = make_creator()
        # Only unclaimed profiles can be claimed.
        CreatorProfile.objects.filter(pk=self.creator.pk).update(user=None)
        self.profile_link = f"https://hub.test{self.creator.get_absolute_url()}"
        mail.outbox.clear()

    def _report(self, content_url):
        self.client.post(reverse("report_content"), {
            "content_type": "post", "content_id": "p1",
            "content_url": content_url, "reason": "Spam",
        })
        return mail.outbox[0].body

    def test_report(self):
        self.assertIn("URL: https://hub.test/community/p1/", self._report("/community/p1/"))

    def test_report_joins_only_real_paths_to_our_domain(self):
        """The form supplies this value: "@evil.test" must not become
        https://hub.test@evil.test, which leads to evil.test."""
        self.assertIn("URL: @evil.test/x", self._report("@evil.test/x"))

    def test_claim_request(self):
        self.client.post(reverse("request_claim", args=["creator", self.creator.slug]))
        self.assertIn(self.profile_link, mail.outbox[0].body)

    def test_removal_request(self):
        self.client.post(
            reverse("request_removal", args=["creator", self.creator.slug]),
            {"reason": "Not me"},
        )
        self.assertIn(self.profile_link, mail.outbox[0].body)
