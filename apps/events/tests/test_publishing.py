"""The first event from a brand-new account waits for an admin."""

from datetime import timedelta

from django.core import mail
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from apps.core.models import Notification
from apps.core.suspension import set_suspended
from apps.events.models import Event
from apps.events.publishing import needs_review

from .helpers import make_creator, make_event, make_user, make_venue


@override_settings(ADMINS=[("Admin", "admin@example.com")])
class FirstEventReviewTest(TestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        self.user = make_user()
        self.venue = make_venue(name="The Hall")
        self.staff = make_user(is_staff=True, is_superuser=True)

    def post(self, url, user=None, **data):
        self.client.force_login(user or self.user)
        return self.client.post(url, {
            "title": "First Show", "event_type": "concert", "is_free": "on",
            "start_datetime": "2030-01-01T19:00", "is_published": "on",
            "venue": self.venue.pk, **data,
        }, follow=True)

    def create(self, **data):
        response = self.post(reverse("events:create"), **data)
        return Event.objects.latest("created_at"), response

    def test_waits_and_is_hidden(self):
        event, response = self.create()
        self.assertEqual((event.is_published, event.awaiting_review), (False, True))
        self.assertContains(response, "Waiting for approval")
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(Notification.objects.count(), 0)  # the venue isn't told yet
        self.client.logout()
        self.assertEqual(self.client.get(event.get_absolute_url()).status_code, 404)
        self.assertNotContains(self.client.get(reverse("events:listing")), "First Show")

    def test_second_event_waits_too(self):
        self.create()
        self.assertTrue(self.create(title="Second")[0].awaiting_review)

    def test_a_draft_does_not_wait(self):
        event, _ = self.create(is_published="")
        self.assertFalse(event.awaiting_review)
        self.assertEqual(mail.outbox, [])
        self.post(reverse("events:edit", args=[event.slug]))
        event.refresh_from_db()
        self.assertEqual((event.is_published, event.awaiting_review), (False, True))

    def test_duplicating_waits(self):
        source = make_event(created_by=self.user, is_published=False)
        self.post(reverse("events:duplicate", args=[source.slug]), title="Copy")
        self.assertTrue(Event.objects.get(title="Copy").awaiting_review)

    def test_editing_keeps_it_waiting_without_more_email(self):
        event, _ = self.create()
        edit = reverse("events:edit", args=[event.slug])
        self.assertTrue(self.client.get(edit).context["form"]["is_published"].value())
        self.post(edit, title="Fixed typo")
        event.refresh_from_db()
        self.assertTrue(event.awaiting_review)
        self.assertEqual(len(mail.outbox), 1)

    def test_admin_approves(self):
        event, _ = self.create()
        self.client.force_login(self.staff)
        self.assertEqual(self.client.get(event.get_absolute_url()).status_code, 200)
        self.assertContains(self.client.get(reverse("admin_dashboard")), "First Show")
        self.client.post(reverse("admin:events_event_changelist"),
                         {"action": "approve_events", "_selected_action": [event.pk]})
        event.refresh_from_db()
        self.assertEqual((event.is_published, event.awaiting_review), (True, False))
        self.assertTrue(self.user.notifications.filter(message__contains="approved").exists())
        self.assertTrue(self.venue.user.notifications.filter(message__contains="listed at").exists())
        self.assertFalse(self.create(title="Next")[0].awaiting_review)

    def test_admin_returns_it(self):
        event, _ = self.create()
        self.client.force_login(self.staff)
        self.client.post(reverse("admin:events_event_changelist"),
                         {"action": "return_events", "_selected_action": [event.pk]})
        event.refresh_from_db()
        self.assertEqual((event.is_published, event.awaiting_review), (False, False))
        self.assertTrue(self.user.notifications.filter(message__contains="wasn't approved").exists())

    def test_admin_page_shows_the_event(self):
        event, _ = self.create()
        self.client.force_login(self.staff)
        self.assertEqual(
            self.client.get(reverse("admin:events_event_change", args=[event.pk])).status_code, 200)

    def test_suspension_takes_it_out_of_the_queue(self):
        event, _ = self.create()
        set_suspended(self.user.profile, True)
        set_suspended(self.user.profile, False)
        event.refresh_from_db()
        self.assertEqual((event.is_published, event.awaiting_review), (False, False))

    def test_who_is_trusted(self):
        self.assertTrue(needs_review(self.user))
        self.assertTrue(needs_review(make_creator(publish_status="pending").user))
        self.assertFalse(needs_review(make_user(date_joined=timezone.now() - timedelta(days=8))))
        self.assertFalse(needs_review(make_creator().user))
        self.assertFalse(needs_review(self.staff))
        # An owner chose them as a manager, which isn't an admin's approval.
        self.venue.managers.add(self.user)
        self.assertTrue(needs_review(self.user))
