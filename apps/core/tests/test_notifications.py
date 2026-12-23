"""
Tests for apps.core.notifications — the email-and-in-app
profile-review helpers that fan out from the views layer:

  notify_admin_profile_submitted   → admins, when a profile enters
                                     pending-review state.
  notify_profile_approved          → the profile owner, when an admin
                                     approves their profile.

We pin the email backend to the locmem backend so `mail.outbox`
collects messages without leaving files in /tmp/oilregion-emails/.
"""

from django.core import mail
from django.test import TestCase, override_settings
from django.urls import reverse

from apps.core.models import Notification
from apps.core.notifications import (
    notify_admin_profile_submitted,
    notify_profile_approved,
)
from apps.creators.tests.helpers import make_creator, make_user
from apps.venues.tests.helpers import make_venue


@override_settings(
    EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
    WAGTAILADMIN_BASE_URL="https://hub.test",
)
class NotifyAdminProfileSubmittedTest(TestCase):
    def setUp(self):
        mail.outbox.clear()

    @override_settings(ADMINS=[("Admin One", "a@example.com"),
                               ("Admin Two", "b@example.com")])
    def test_creator_profile_emails_all_admins(self):
        c = make_creator(user=make_user(), display_name="Sender Creator",
                         publish_status="pending")
        notify_admin_profile_submitted(c)
        self.assertEqual(len(mail.outbox), 1)
        msg = mail.outbox[0]
        self.assertIn("Creator", msg.subject)
        self.assertIn("Sender Creator", msg.subject)
        self.assertSetEqual(set(msg.to), {"a@example.com", "b@example.com"})
        # Message body contains the admin URL pointing at the right model.
        self.assertIn(f"https://hub.test{reverse('admin:creators_creatorprofile_change', args=[c.pk])}", msg.body)

    @override_settings(ADMINS=[("Admin", "a@example.com")])
    def test_venue_profile_emails_admins_with_venue_subject(self):
        v = make_venue(user=make_user(), name="Sender Venue",
                       publish_status="pending")
        notify_admin_profile_submitted(v)
        msg = mail.outbox[0]
        self.assertIn("Venue", msg.subject)
        self.assertIn("Sender Venue", msg.subject)
        self.assertIn(f"https://hub.test{reverse('admin:venues_venueprofile_change', args=[v.pk])}", msg.body)

    @override_settings(ADMINS=[],
                       DEFAULT_FROM_EMAIL="fallback@example.com")
    def test_falls_back_to_default_from_email_when_no_admins(self):
        c = make_creator(user=make_user())
        notify_admin_profile_submitted(c)
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, ["fallback@example.com"])


@override_settings(
    EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
    WAGTAILADMIN_BASE_URL="https://hub.test",
)
class NotifyProfileApprovedTest(TestCase):
    def setUp(self):
        mail.outbox.clear()

    def test_creator_approval_creates_notification_and_emails_owner(self):
        owner = make_user()
        c = make_creator(user=owner, display_name="Approved Creator")
        notify_profile_approved(c)
        notif = Notification.objects.get(recipient=owner)
        self.assertEqual(
            notif.notification_type,
            Notification.NotificationType.PROFILE_APPROVED,
        )
        self.assertIn("Approved Creator", notif.message)
        self.assertEqual(notif.url, c.get_absolute_url())
        # And an email landed in the outbox addressed to the owner.
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, [owner.email])
        self.assertIn("approved", mail.outbox[0].body.lower())
        self.assertIn(f"https://hub.test{c.get_absolute_url()}", mail.outbox[0].body)

    def test_venue_approval_uses_venue_url_and_name(self):
        owner = make_user()
        v = make_venue(user=owner, name="Approved Venue")
        notify_profile_approved(v)
        notif = Notification.objects.get(recipient=owner)
        self.assertIn("Approved Venue", notif.message)
        self.assertEqual(notif.url, v.get_absolute_url())
        self.assertIn("approved", mail.outbox[0].body.lower())
        self.assertIn(f"https://hub.test{v.get_absolute_url()}", mail.outbox[0].body)
