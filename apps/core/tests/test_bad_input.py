"""Input no browser sends must get an error message, not a server error."""

import uuid

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from apps.core.models import Report


class NullByteTest(TestCase):
    def test_refused_in_the_query_string(self):
        for url in ("/search/?q=a%00b", "/events/?type=%00", "/creators/?%00=1"):
            with self.subTest(url):
                self.assertEqual(self.client.get(url).status_code, 400)

    def test_refused_in_a_form(self):
        r = self.client.post(reverse("submit_feedback"), {"message": "a\x00b"})
        self.assertEqual(r.status_code, 400)

    def test_ordinary_requests_are_untouched(self):
        self.assertEqual(self.client.get("/search/?q=caf%C3%A9").status_code, 200)

    def test_webhook_can_still_read_the_raw_body(self):
        """It checks a signature, so nothing may read the body first."""
        r = self.client.post("/shop/webhooks/stripe/", {"a": "b"})
        self.assertEqual(r.status_code, 400)
        self.assertNotEqual(r.content, b"Bad request")


class ReportReturnAddressTest(TestCase):
    def test_value_that_is_not_an_address_goes_home(self):
        user = get_user_model().objects.create_user("reporter", password="x")
        self.client.force_login(user)
        for value in ("a b", "-1", "search", ""):
            with self.subTest(value):
                r = self.client.post(reverse("report_content"), {
                    "content_type": Report.ContentType.values[0],
                    "content_id": str(uuid.uuid4()),
                    "content_url": value,
                    "reason": "Spam",
                })
                self.assertRedirects(r, "/", fetch_redirect_response=False)
