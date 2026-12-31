"""Asking for something to be removed, without an account."""

from unittest import mock

from django.core import mail
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.urls import reverse

from apps.core.models import ModerationEvent, Report


@override_settings(ADMINS=[("Admin", "admin@example.com")])
class TakedownTest(TestCase):
    url = "/removal/"
    valid = {
        "kind": "intimate", "location": "http://testserver/creators/ann/?x=1",
        "details": "The second photo is of me.", "name": "Bo Example",
        "email": "bo@example.com", "good_faith": "on",
    }

    def setUp(self):
        cache.clear()  # the limit is cache-backed

    def send(self, **changes):
        return self.client.post(self.url, {**self.valid, **changes})

    def errors(self, **changes):
        return set(self.send(**changes).context["form"].errors)

    def test_intimate_image_request(self):
        response = self.client.post(self.url, self.valid, follow=True)
        self.assertContains(response, "within 48 hours")
        report = Report.objects.get()
        self.assertEqual((report.content_type, report.reporter), ("removal", None))
        self.assertEqual(report.content_url, "/creators/ann/?x=1")
        for text in ("48 HOURS", "second photo", "Bo Example", "bo@example.com", "good faith"):
            self.assertIn(text, report.reason)
        self.assertIn("48 hours", mail.outbox[0].subject)

    def test_personal_details_stay_out_of_the_email_and_permanent_log(self):
        self.send()
        event = ModerationEvent.objects.get()
        kept = f"{event.target} {event.detail} {mail.outbox[0].subject} {mail.outbox[0].body}"
        for text in ("second photo", "Bo Example", "bo@example.com", "creators/ann"):
            self.assertNotIn(text, kept)
        self.assertIn(reverse("admin:core_report_change", args=[Report.objects.get().pk]), kept)

    def test_what_each_kind_needs(self):
        blank = {"name": "", "email": "", "good_faith": ""}
        self.assertEqual(self.errors(**blank), {"name", "email", "good_faith"})
        self.assertEqual(
            self.errors(kind="copyright", **blank), {"name", "email", "good_faith", "authorized"})
        self.assertEqual(self.send(kind="private", **blank).status_code, 302)
        self.assertEqual(self.errors(kind="", location="", details=""),
                         {"kind", "location", "details"})

    def test_other_requests_are_not_marked_urgent(self):
        self.send(kind="copyright", authorized="on")
        self.assertNotIn("48", mail.outbox[0].subject)
        self.assertIn("perjury", Report.objects.get().reason)

    def test_any_description_of_the_place_is_accepted(self):
        for place in ("the May art walk poster", "https://files.example.net/a.jpg", "http://[bad", "//x.org/a"):
            with self.subTest(place=place):
                self.assertEqual(self.send(location=place).status_code, 302)

    def test_report_links_fill_in_the_page(self):
        page = self.client.get(self.url, {"page": "/events/walk/"})
        self.assertContains(page, "http://testserver/events/walk/")
        for bad in ("https://evil.example/", "//evil.example/", "javascript:alert(1)"):
            self.assertNotContains(self.client.get(self.url, {"page": bad}), "evil.example/")

    def test_a_failed_email_does_not_lose_the_request(self):
        with mock.patch("apps.core.notifications.send_mail", side_effect=ConnectionError), \
                self.assertLogs("apps.core.notifications", "ERROR"):
            self.assertEqual(self.send().status_code, 302)
        self.assertEqual(Report.objects.count(), 1)

    def test_limit_keeps_what_was_typed(self):
        for _ in range(10):
            self.send()
        response = self.send()
        self.assertContains(response, "wait an hour")
        self.assertContains(response, "The second photo is of me.")
        self.assertEqual(Report.objects.count(), 10)

    def test_footer_links_to_it(self):
        self.assertContains(self.client.get("/events/"), f'href="{self.url}"')
