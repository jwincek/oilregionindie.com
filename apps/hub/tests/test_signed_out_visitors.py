"""What people see before they sign in, and where signing in takes them."""

from urllib.parse import quote

from allauth.account.models import EmailAddress
from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from apps.core.models import Notification
from apps.core.signals import CAME_FROM
from apps.creators.tests.helpers import make_band
from apps.events.tests.helpers import make_event, make_past_event, make_user, make_venue

LOGIN = "/accounts/login/?next="


class SignInLinkTest(TestCase):
    def test_pages_say_what_signing_in_is_for(self):
        event = make_event()
        for page, words in (
            (event.get_absolute_url(), "Going? Sign in to say so"),
            (make_band().get_absolute_url(), "Sign in to follow"),
            (make_venue().get_absolute_url(), "Sign in to follow"),
            (reverse("community:index"), "Sign in to post"),
        ):
            with self.subTest(page=page):
                response = self.client.get(page)
                self.assertContains(response, words)
                self.assertContains(response, LOGIN + quote(page, safe=""))
                self.client.force_login(make_user())
                self.assertNotContains(self.client.get(page), words)
                self.client.logout()

    def test_filters_are_kept(self):
        response = self.client.get(reverse("events:listing") + "?type=concert&q=a b")
        self.assertContains(response, LOGIN + "%2Fevents%2F%3Ftype%3Dconcert%26q%3Da%2520b")

    def test_signing_in_returns_to_the_page(self):
        user, page = make_user(), make_event().get_absolute_url()
        user.set_password("Journey-pass-1")
        user.save()
        EmailAddress.objects.create(user=user, email=user.email, verified=True, primary=True)
        response = self.client.post(reverse("account_login"), {
            "login": user.username, "password": "Journey-pass-1", "next": page})
        self.assertRedirects(response, page)

    def test_sign_in_and_sign_up_pages_pass_it_on(self):
        for here, there in (("account_login", "account_signup"), ("account_signup", "account_login")):
            page = self.client.get(reverse(here), {"next": "/events/x/"})
            self.assertContains(page, f'{reverse(there)}?next=%2Fevents%2Fx%2F')
            # Not a page that leads back to itself.
            self.assertNotContains(self.client.get(reverse(here)), "?next=")

    def sign_up(self, page):
        self.client.post(reverse("account_signup"), {
            "email": "new@example.net", "username": "newperson", "password1": "Journey-pass-1",
            "password2": "Journey-pass-1", "terms": "on", "next": page})
        self.assertTrue(get_user_model().objects.filter(username="newperson").exists())
        return self.client.session.get(CAME_FROM)

    def test_the_welcome_page_links_back(self):
        page = make_event().get_absolute_url()
        self.assertEqual(self.sign_up(page), page)
        self.client.force_login(get_user_model().objects.get(username="newperson"))
        response = self.client.get(reverse("welcome"))
        self.assertContains(response, f'href="{page}"')

    def test_it_never_links_to_another_site(self):
        self.assertIsNone(self.sign_up("https://evil.example/"))


class NotificationAndPreviewTest(TestCase):
    def test_new_notifications_are_marked_once(self):
        user = make_user()
        Notification.objects.create(recipient=user, notification_type="event", message="Hello")
        self.client.force_login(user)
        url = reverse("notifications")
        self.assertContains(self.client.get(url), "border-l-4")
        self.assertNotContains(self.client.get(url), "border-l-4")

    def test_past_events_open_on_a_preview_for_the_people_who_run_it(self):
        owner = make_user()
        band = make_band(user=owner, publish_status="draft")
        venue = make_venue(user=owner, publish_status="draft")
        make_past_event(venue=venue, title="Long Ago")
        for app, page in (("creators", band), ("venues", venue)):
            url = reverse(f"{app}:profile_events", args=[page.slug]) + "?show=past"
            self.client.force_login(owner)
            self.assertEqual(self.client.get(url).status_code, 200)
            self.client.force_login(make_user())
            self.assertEqual(self.client.get(url).status_code, 404)
            self.client.logout()
            self.assertEqual(self.client.get(url).status_code, 404)
