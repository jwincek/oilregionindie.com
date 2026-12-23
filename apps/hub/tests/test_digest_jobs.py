"""
Tests for the ways a digest run is started: the scheduled task and the
send_digests command. The digest itself is covered in test_digest.py.
"""

from datetime import timedelta
from io import StringIO

from django.core import mail
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.utils import timezone

from apps.community.models import CommunityPost
from apps.creators.tests.helpers import make_creator, make_user
from apps.hub import tasks as hub_tasks


# ---------------------------------------------------------------------------
# apps.hub.tasks.send_weekly_digests
# ---------------------------------------------------------------------------


@override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend")
class SendWeeklyDigestsTaskTest(TestCase):
    def test_returns_summary_string_with_counts(self):
        mail.outbox.clear()
        fan = make_user()
        creator_user = make_user()
        creator = make_creator(user=creator_user)
        fan.profile.followed_creators.add(creator)
        CommunityPost.objects.create(
            author=creator_user, title="Real post", body="b",
        )
        # A second user with no follows — counted in `skipped`.
        make_user()
        result = hub_tasks.send_weekly_digests()
        self.assertIn("Sent 1", result)
        self.assertIn("skipped", result)
        self.assertEqual(len(mail.outbox), 1)


# ---------------------------------------------------------------------------
# send_digests command (the CLI; underlying digest is tested elsewhere)
# ---------------------------------------------------------------------------


@override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend")
class SendDigestsCommandTest(TestCase):
    def setUp(self):
        mail.outbox.clear()
        self.fan = make_user()
        self.creator_user = make_user()
        self.creator = make_creator(user=self.creator_user)
        self.fan.profile.followed_creators.add(self.creator)

    def test_dry_run_reports_counts_without_sending(self):
        CommunityPost.objects.create(
            author=self.creator_user, title="Activity", body="b",
        )
        out = StringIO()
        call_command("send_digests", "--dry-run", stdout=out)
        self.assertEqual(len(mail.outbox), 0)
        text = out.getvalue()
        self.assertIn("would send 1", text)
        self.assertIn(self.fan.email, text)

    def test_default_run_sends_digests(self):
        CommunityPost.objects.create(
            author=self.creator_user, title="Activity", body="b",
        )
        out = StringIO()
        call_command("send_digests", stdout=out)
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn("sent 1", out.getvalue())

    def test_days_flag_passes_window_to_digest(self):
        # Post created 10 days ago — outside default 7d window.
        old_post = CommunityPost.objects.create(
            author=self.creator_user, title="Old", body="b",
        )
        CommunityPost.objects.filter(pk=old_post.pk).update(
            created_at=timezone.now() - timedelta(days=10),
        )
        # --days 30 → activity is in range.
        out = StringIO()
        call_command("send_digests", "--days", "30", stdout=out)
        self.assertIn("sent 1", out.getvalue())
