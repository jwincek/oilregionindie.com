"""
Brute-force lockout, tested through allauth's real sign-in form: the parts
that depend on our configuration, not axes' own mechanics.
"""

from datetime import timedelta

from axes.models import AccessAttempt, AccessLog
from django.conf import settings
from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

User = get_user_model()


@override_settings(
    ACCOUNT_EMAIL_VERIFICATION="none",
    # allauth has its own short limit, which would hide whether axes works.
    ACCOUNT_RATE_LIMITS=False,
)
class AxesLockoutTest(TestCase):
    def setUp(self):
        for name in ("LockTest", "other"):
            User.objects.create_user(
                username=name, email=f"{name.lower()}@example.com", password="correct-password",
            )

    def sign_in(self, login="LockTest", password="correct-password", **extra):
        return self.client.post(
            reverse("account_login"), {"login": login, "password": password}, **extra,
        )

    def fail(self, times, login="LockTest"):
        for _ in range(times):
            response = self.sign_in(login, "wrong")
        return response

    def signed_in(self):
        return "_auth_user_id" in self.client.session

    def test_lockout_page(self):
        self.assertEqual(self.fail(settings.AXES_FAILURE_LIMIT - 1).status_code, 200)
        response = self.fail(1)
        self.assertTemplateUsed(response, "account/lockout.html")
        self.assertContains(response, "30 minutes", status_code=429)
        self.assertContains(response, reverse("account_reset_password"), status_code=429)

    def test_correct_password_is_refused_while_locked(self):
        self.fail(settings.AXES_FAILURE_LIMIT)
        for login in ("LockTest", "locktest", "LockTest@example.com"):
            self.assertEqual(self.sign_in(login).status_code, 429, login)
            self.assertFalse(self.signed_in())

    def test_username_and_email_share_one_count(self):
        self.fail(settings.AXES_FAILURE_LIMIT - 1, "locktest")
        self.assertEqual(self.fail(1, "locktest@example.com").status_code, 429)

    def test_successful_sign_ins_are_not_recorded(self):
        """The privacy policy says so."""
        self.sign_in()
        self.assertTrue(self.signed_in())
        self.client.logout()
        self.assertFalse(AccessLog.objects.exists())

    def test_other_accounts_and_addresses_are_not_locked(self):
        self.fail(settings.AXES_FAILURE_LIMIT)
        self.assertEqual(self.sign_in("other").status_code, 302)
        self.client.logout()
        self.assertEqual(self.sign_in(REMOTE_ADDR="203.0.113.9").status_code, 302)

    def test_retrying_does_not_extend_the_wait(self):
        self.fail(settings.AXES_FAILURE_LIMIT)
        AccessAttempt.objects.update(attempt_time=timezone.now() - timedelta(minutes=29))
        self.assertEqual(self.fail(1).status_code, 429)
        AccessAttempt.objects.update(
            attempt_time=AccessAttempt.objects.get().attempt_time - timedelta(minutes=2),
        )
        self.sign_in()
        self.assertTrue(self.signed_in())

    def test_signing_in_clears_the_count(self):
        self.fail(settings.AXES_FAILURE_LIMIT - 1, "locktest@example.com")
        self.sign_in()
        self.assertFalse(AccessAttempt.objects.exists())
