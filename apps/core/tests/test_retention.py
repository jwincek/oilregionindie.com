"""
Tiered data retention (issue #93): the prune task ages out routine
change-history and stale notifications, account deletion is real
erasure, and the ModerationEvent safety record is never touched.
"""
from datetime import timedelta

from axes.models import AccessAttempt
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from apps.core.models import ModerationEvent, Notification, Report, UserProfile
from apps.core.tasks import prune_old_data
from apps.creators.tests.helpers import make_user


@override_settings(
    HISTORY_RETENTION_DAYS=180,
    NOTIFICATION_RETENTION_DAYS=90,
    RESOLVED_REPORT_RETENTION_DAYS=365,
)
class PruneOldDataTest(TestCase):
    def _age(self, qs, days):
        qs.update(created_at=timezone.now() - timedelta(days=days))

    def test_prunes_old_read_notifications_only(self):
        user = make_user()
        old = Notification.objects.create(recipient=user, notification_type="event", message="old", is_read=True)
        self._age(Notification.objects.filter(pk=old.pk), 100)
        recent = Notification.objects.create(recipient=user, notification_type="event", message="recent", is_read=True)
        unread = Notification.objects.create(recipient=user, notification_type="event", message="unread", is_read=False)
        self._age(Notification.objects.filter(pk=unread.pk), 100)

        prune_old_data()

        self.assertFalse(Notification.objects.filter(pk=old.pk).exists())    # old + read -> gone
        self.assertTrue(Notification.objects.filter(pk=recent.pk).exists())  # recent -> kept
        self.assertTrue(Notification.objects.filter(pk=unread.pk).exists())  # unread -> kept

    def test_prunes_old_resolved_reports_only(self):
        old = Report.objects.create(
            content_type="profile", content_id="x", reason="r",
            status="dismissed", resolved_at=timezone.now() - timedelta(days=400),
        )
        open_report = Report.objects.create(
            content_type="profile", content_id="y", reason="r", status="pending",
        )
        prune_old_data()
        self.assertFalse(Report.objects.filter(pk=old.pk).exists())
        self.assertTrue(Report.objects.filter(pk=open_report.pk).exists())

    def test_prunes_old_failed_sign_ins(self):
        for name in ("old", "new"):
            AccessAttempt.objects.create(
                username=name, ip_address="192.0.2.1", failures_since_start=1)
        AccessAttempt.objects.filter(username="old").update(
            attempt_time=timezone.now() - timedelta(days=2))
        prune_old_data()
        self.assertEqual([a.username for a in AccessAttempt.objects.all()], ["new"])

    def test_prunes_old_change_history(self):
        Hist = UserProfile.history.model
        user = make_user()
        user.profile.display_name = "Edited"
        user.profile.save()
        Hist.objects.filter(user_id=user.pk).update(
            history_date=timezone.now() - timedelta(days=200)
        )
        prune_old_data()
        cutoff = timezone.now() - timedelta(days=180)
        self.assertFalse(
            Hist.objects.filter(user_id=user.pk, history_date__lt=cutoff).exists()
        )


class ErasureTest(TestCase):
    def test_deletion_purges_history_but_keeps_moderation_log(self):
        Hist = UserProfile.history.model
        user = make_user()
        user.profile.display_name = "Edited"
        user.profile.save()
        pk = user.pk
        self.assertTrue(Hist.objects.filter(user_id=pk).exists())
        # A durable safety record about this user must survive erasure.
        ModerationEvent.log(
            ModerationEvent.EventType.ACCOUNT_SUSPENDED, target=user.get_username()
        )

        self.client.force_login(user)
        self.client.post(reverse("delete_account"), {"confirm": "DELETE"})

        self.assertFalse(Hist.objects.filter(user_id=pk).exists())  # erased for real
        self.assertTrue(ModerationEvent.objects.exists())           # log persists
