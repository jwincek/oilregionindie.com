"""Limits on what one visitor can do, counted per visitor."""
from unittest import mock

from django.core import mail
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.urls import reverse

from apps.core.models import Feedback, Report
from apps.creators.tests.helpers import make_user
from apps.venues.tests.helpers import make_venue


@override_settings(ADMINS=[("Admin", "admin@example.com")])
class AbuseLimitsTest(TestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)

    def feedback(self, ip="203.0.113.1", **data):
        return self.client.post(
            reverse("submit_feedback"), {"body": "Hello", **data}, HTTP_X_FORWARDED_FOR=ip,
        )

    def test_feedback_is_limited_per_visitor(self):
        for _ in range(7):
            self.feedback()
        self.assertEqual(Feedback.objects.count(), 5)
        self.assertEqual(len(mail.outbox), 5)
        self.feedback(ip="203.0.113.2")
        self.assertEqual(Feedback.objects.count(), 6)

    def test_unknown_feedback_type_becomes_general(self):
        self.assertEqual(self.feedback(feedback_type="a\nb").status_code, 302)
        self.assertIn("Something else", mail.outbox[0].subject)

    def test_claims_are_limited(self):
        venues = [make_venue(name=f"Hall {n}") for n in range(7)]
        type(venues[0]).objects.update(user=None)
        self.client.force_login(make_user())
        for venue in venues:
            self.client.post(reverse("request_claim", args=["venue", venue.slug]))
        self.assertEqual(len(mail.outbox), 5)

    def test_geocoding_is_limited(self):
        self.client.force_login(make_user())
        with mock.patch("apps.core.geocoding.search_candidates", return_value=[1]) as search:
            for _ in range(62):
                r = self.client.get(reverse("geocode_search"), {"q": "x"})
        self.assertEqual(search.call_count, 60)
        self.assertEqual(r.json(), {"results": []})

    def test_report_type_must_be_a_real_one(self):
        self.client.force_login(make_user())
        r = self.client.post(reverse("report_content"), {
            "content_type": "x" * 50, "content_id": "1", "reason": "Because",
        })
        self.assertEqual(r.status_code, 302)
        self.assertFalse(Report.objects.exists())

    def test_removal_form_keeps_draft_names_private(self):
        venue = make_venue(name="Not Announced", publish_status="draft")
        r = self.client.get(reverse("request_removal", args=["venue", venue.slug]))
        self.assertEqual(r.status_code, 404)

    def test_one_visitor_cannot_use_up_everyones_sign_ins(self):
        """Behind nginx every request has the same REMOTE_ADDR."""
        make_user(username="ann", password="right-password-1")

        def sign_in(ip, login, password):
            return self.client.post(reverse("account_login"), {
                "login": login, "password": password,
            }, REMOTE_ADDR="172.18.0.5", HTTP_X_FORWARDED_FOR=ip)

        codes = [sign_in("203.0.113.1", f"nobody{i}", "wrong") for i in range(40)]
        self.assertTrue(
            codes[-1].status_code == 429 or "Too many" in codes[-1].content.decode()
        )
        r = sign_in("203.0.113.2", "ann", "right-password-1")
        self.assertNotEqual(r.status_code, 429)
        self.assertNotIn("Too many", r.content.decode())
