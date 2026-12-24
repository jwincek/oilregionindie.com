"""Changing an email address or password, using the pages' own forms."""

import re

from allauth.account.models import EmailAddress
from django.core import mail
from django.test import TestCase
from django.urls import reverse

from apps.creators.tests.helpers import make_user


class AccountPagesTest(TestCase):
    def setUp(self):
        self.user = make_user(email="old@example.com")
        self.user.set_password("first-Pass-91")
        self.user.save()
        EmailAddress.objects.create(user=self.user, email="old@example.com", primary=True, verified=True)
        self.client.force_login(self.user)
        self.url = reverse("account_email")

    def add(self, address):
        return self.client.post(self.url, {"email": address, "action_add": ""}, follow=True)

    def test_email_can_be_changed(self):
        self.assertContains(self.client.get(reverse("preferences")), self.url)
        page = self.add("new@example.com")
        self.assertNotContains(page, 'name="action_primary"')  # not confirmed yet
        self.assertContains(page, 'name="action_send"')
        link = re.search(r"http\S+/confirm-email/\S+", mail.outbox[0].body).group()
        self.client.post(link)
        self.assertContains(self.client.get(self.url), 'name="action_primary"')
        self.client.post(self.url, {"email": "new@example.com", "action_primary": ""})
        self.user.refresh_from_db()
        self.assertEqual(self.user.email, "new@example.com")
        self.client.post(self.url, {"email": "old@example.com", "action_remove": ""})
        self.assertEqual(EmailAddress.objects.get(user=self.user).email, "new@example.com")

    def test_email_problem_is_explained(self):
        self.assertContains(self.add("old@example.com"), 'role="alert"')

    def test_page_links_work_without_a_profile(self):
        self.assertNotContains(self.client.get(self.url), reverse("creators:edit"))

    def test_password_page_is_ours_and_explains_problems(self):
        url = reverse("account_change_password")
        self.assertContains(self.client.get(url), "site.css")
        fields = {"oldpassword": "wrong", "password1": "second-Pass-92", "password2": "second-Pass-92"}
        self.assertContains(self.client.post(url, fields), "current password")
        r = self.client.post(url, {**fields, "oldpassword": "first-Pass-91"})
        self.assertRedirects(r, reverse("preferences"))  # and still signed in
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password("second-Pass-92"))

    def test_other_allauth_pages_look_like_the_site(self):
        for name in ("account_inactive", "account_reauthenticate"):
            self.assertContains(self.client.get(reverse(name)), "site.css", msg_prefix=name)
