"""
Steps a new member takes that only fail through the real pages. These tests send
what the page's own form holds, not what the view hopes to receive.
"""

import re
from html.parser import HTMLParser

from allauth.account.models import EmailAddress
from django.contrib.auth import get_user_model
from django.core import mail
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.urls import reverse

from apps.core.models import Notification
from apps.events.models import BookingRequest
from apps.events.tests.helpers import (
    make_booking_request, make_creator, make_user, make_venue,
)

PASSWORD = "Journey-pass-1"


class FormFields(HTMLParser):
    """The named inputs and buttons of the form with this action, in page order."""

    def __init__(self, action):
        super().__init__()
        self.action, self.inside, self.fields = action, False, []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "form":
            self.inside = attrs.get("action") == self.action
        elif self.inside and tag in ("input", "button", "textarea") and attrs.get("name"):
            self.fields.append((tag, attrs["name"], attrs.get("value") or ""))

    def handle_endtag(self, tag):
        if tag == "form":
            self.inside = False


class AnswerBookingTest(TestCase):
    def setUp(self):
        self.owner = make_user()
        self.booking = make_booking_request(
            creator=make_creator(user=make_user()), venue=make_venue(user=self.owner),
        )
        self.client.force_login(self.owner)

    def press(self, answer):
        page = self.client.get(reverse("events:booking_detail", args=[self.booking.pk]))
        url = reverse("events:booking_respond", args=[self.booking.pk])
        form = FormFields(url)
        form.feed(page.content.decode())
        data = {}
        for tag, name, value in form.fields:
            if tag != "button" or value == answer:
                data.setdefault(name, []).append(value)
        self.assertIn(answer, data["action"])
        response = self.client.post(url, data, follow=True)
        self.booking.refresh_from_db()
        return response

    def test_accept_button(self):
        self.press("accept")
        self.assertEqual(self.booking.status, BookingRequest.Status.ACCEPTED)

    def test_decline_button(self):
        self.press("decline")
        self.assertEqual(self.booking.status, BookingRequest.Status.DECLINED)

    def test_the_result_is_shown_once(self):
        self.assertContains(self.press("accept"), "Booking request accepted.", count=1)

    def test_an_unclear_answer_says_so(self):
        response = self.client.post(
            reverse("events:booking_respond", args=[self.booking.pk]), {}, follow=True,
        )
        self.assertContains(response, "wasn&#x27;t saved")


@override_settings(
    TURNSTILE_SITE_KEY="", TURNSTILE_SECRET_KEY="",
    WAGTAIL_SITE_NAME="Test Hub", WAGTAILADMIN_BASE_URL="https://hub.test",
)
class NewMemberTest(TestCase):
    def setUp(self):
        cache.clear()  # allauth won't email one address twice in 3 minutes

    def test_reaches_the_welcome_page_after_confirming(self):
        self.client.post(reverse("account_signup"), {
            "email": "new@example.com", "username": "newmember",
            "password1": PASSWORD, "password2": PASSWORD,
        })
        link = re.search(r"https?://[^/]+(/accounts/confirm-email/\S+)", mail.outbox[-1].body)[1]
        page = self.client.get(link, follow=True)
        if not EmailAddress.objects.get(email="new@example.com").verified:
            page = self.client.post(link, follow=True)
        response = self.client.post(reverse("account_login"), {
            "login": "newmember", "password": PASSWORD,
            "next": page.context["redirect_field_value"],
        })
        self.assertRedirects(response, reverse("welcome"))

    def test_account_emails_name_this_hub(self):
        make_user(email="member@example.org")
        self.client.post(reverse("account_signup"), {
            "email": "new@example.org", "username": "newmember",
            "password1": PASSWORD, "password2": PASSWORD,
        })
        self.client.post(reverse("account_reset_password"), {"email": "member@example.org"})
        self.assertEqual(len(mail.outbox), 2)
        for message in mail.outbox:
            with self.subTest(subject=message.subject):
                self.assertTrue(message.subject.startswith("[Test Hub] "))
                self.assertIn("Hello from Test Hub!", message.body)
                self.assertNotIn("example.com", message.body)


class ApproveFromEditPageTest(TestCase):
    """The dashboard's Review link opens the edit page, not the list."""

    def setUp(self):
        self.admin = get_user_model().objects.create_superuser("chief", "chief@example.com", PASSWORD)
        self.client.force_login(self.admin)

    def save(self, profile, status):
        kind = profile._meta
        url = reverse(f"admin:{kind.app_label}_{kind.model_name}_change", args=[profile.pk])
        page = self.client.get(url)
        data = {}
        forms = [page.context["adminform"].form]
        for formset in page.context["inline_admin_formsets"]:
            forms += [formset.formset.management_form]
        for form in forms:
            for field in form:
                value = field.value()
                if (value or value == 0) and value is not False and field.html_name not in data:
                    data[field.html_name] = value
        for name in list(data):
            if name.endswith("-TOTAL_FORMS"):
                data[name] = 0
        response = self.client.post(url, {**data, "publish_status": status})
        self.assertEqual(response.status_code, 302)
        profile.refresh_from_db()
        self.assertEqual(profile.publish_status, status)
        return Notification.objects.filter(
            recipient=profile.user, notification_type="profile_approved",
        ).count()

    def test_the_owner_is_told(self):
        for profile in (
            make_creator(user=make_user(), publish_status="pending"),
            make_venue(user=make_user(), publish_status="pending"),
        ):
            with self.subTest(profile=profile):
                self.assertEqual(self.save(profile, "published"), 1)
                self.assertEqual(self.save(profile, "published"), 1)  # not again

    def test_other_changes_are_quiet(self):
        profile = make_creator(user=make_user(), publish_status="published")
        self.assertEqual(self.save(profile, "draft"), 0)
