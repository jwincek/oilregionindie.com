"""An account on legal hold, and everything in it, is kept."""

from datetime import timedelta
from io import StringIO

from django.core import mail
from django.core.files.base import ContentFile
from django.core.files.storage import default_storage, storages
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db.models import ProtectedError
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from apps.core.legal_holds import place_hold, release_hold, secure_file
from apps.core.models import LegalHold, ModerationEvent, Notification, Report
from apps.core.suspension import set_suspended
from apps.core.tasks import prune_old_data
from apps.creators.tests.helpers import make_creator, make_media_item, make_user


class HoldTest(TestCase):
    def setUp(self):
        self.admin = make_user(is_staff=True, is_superuser=True)
        self.user = make_user()
        self.manager = make_user()
        self.creator = make_creator(user=self.user, publish_status="published")
        self.creator.managers.add(self.manager)

    def hold(self, **kwargs):
        hold = LegalHold(user=self.user, reason="Report 123", **kwargs)
        place_hold(hold, self.admin)
        return hold

    def events(self):
        return set(ModerationEvent.objects.values_list("event_type", flat=True))

    def test_it_suspends_the_account_and_hides_its_pages(self):
        self.hold()
        self.user.profile.refresh_from_db()
        self.assertTrue(self.user.profile.is_suspended)
        self.assertEqual(self.client.get(self.creator.get_absolute_url()).status_code, 404)
        self.assertIn("hold_placed", self.events())

    def test_the_account_cannot_be_deleted(self):
        self.hold()
        with self.assertRaises(ProtectedError):
            self.user.delete()
        self.client.force_login(self.user)
        self.client.post(reverse("delete_account"), {"confirm": "DELETE"})
        self.assertTrue(type(self.user).objects.filter(pk=self.user.pk).exists())

    def test_the_admin_cannot_delete_it_either(self):
        self.hold()
        self.client.force_login(self.admin)
        url = reverse("admin:auth_user_delete", args=[self.user.pk])
        self.assertContains(self.client.get(url), "Legal hold on")
        self.client.post(url, {"post": "yes"})
        self.assertTrue(type(self.user).objects.filter(pk=self.user.pk).exists())

    def test_managers_cannot_change_the_page(self):
        self.assertTrue(self.creator.can_be_edited_by(self.manager))
        hold = self.hold()
        self.assertFalse(self.creator.can_be_edited_by(self.manager))
        release_hold(hold, self.admin)
        self.assertTrue(self.creator.can_be_edited_by(self.manager))

    def test_the_suspension_lasts_as_long_as_the_hold(self):
        hold = self.hold()
        self.user.profile.refresh_from_db()
        self.assertFalse(set_suspended(self.user.profile, False))
        release_hold(hold, self.admin)
        self.user.profile.refresh_from_db()
        self.assertTrue(self.user.profile.is_suspended)
        self.assertTrue(set_suspended(self.user.profile, False))
        self.assertIn("hold_released", self.events())
        self.user.delete()

    def test_old_records_are_kept_until_it_ends(self):
        long_ago = timezone.now() - timedelta(days=1000)
        Report.objects.create(content_type="user", content_id="1", reason="x", status="reviewed")
        Report.objects.update(resolved_at=long_ago)
        Notification.objects.create(
            recipient=self.user, notification_type="reply", message="x", is_read=True)
        Notification.objects.update(created_at=long_ago)
        self.creator.history.update(history_date=long_ago)
        hold = self.hold()
        prune_old_data()
        self.assertTrue(Report.objects.exists() and Notification.objects.exists())
        self.assertTrue(self.creator.history.filter(history_date=long_ago).exists())
        release_hold(hold, self.admin)
        prune_old_data()
        self.assertFalse(Report.objects.exists() or Notification.objects.exists())
        self.assertFalse(self.creator.history.filter(history_date=long_ago).exists())

    @override_settings(ADMINS=[("Admin", "admin@example.com")])
    def test_the_admins_are_reminded_once_a_week_from_the_review_date(self):
        hold = self.hold()
        for days_ago, emails in ((-1, 0), (0, 1), (1, 0), (7, 1)):
            mail.outbox.clear()
            hold.review_on = timezone.localdate() - timedelta(days=days_ago)
            hold.save()
            prune_old_data()
            self.assertEqual(len(mail.outbox), emails, days_ago)


class HoldAdminTest(TestCase):
    def setUp(self):
        self.admin = make_user(is_staff=True, is_superuser=True)
        self.user = make_user()
        self.client.force_login(self.admin)

    def add(self, user):
        return self.client.post(reverse("admin:core_legalhold_add"), {
            "user": user.pk, "reason": "Report 123", "review_on": "2030-01-01"})

    def suspended(self):
        self.user.profile.refresh_from_db()
        return self.user.profile.is_suspended

    def test_adding_places_it_and_deleting_releases_it(self):
        self.add(self.user)
        hold = LegalHold.objects.get()
        self.assertEqual(hold.placed_by, self.admin)
        self.assertTrue(self.suspended())
        self.client.post(reverse("admin:core_legalhold_delete", args=[hold.pk]), {"post": "yes"})
        self.assertFalse(LegalHold.objects.exists())
        self.assertTrue(ModerationEvent.objects.filter(event_type="hold_released").exists())

    def test_you_cannot_hold_yourself(self):
        self.assertContains(self.add(self.admin), "lock you out")
        self.assertFalse(LegalHold.objects.exists())

    def test_unsuspending_says_why_it_did_not_work(self):
        self.add(self.user)
        response = self.client.post(reverse("admin:core_userprofile_changelist"), {
            "action": "unsuspend_users", "_selected_action": [str(self.user.profile.pk)]}, follow=True)
        self.assertContains(response, "Release the hold first")
        self.assertTrue(self.suspended())


class SecureFileTest(TestCase):
    def setUp(self):
        self.name = default_storage.save("creators/media/a b.txt", ContentFile(b"evidence"))

    def run_command(self, address):
        out = StringIO()
        call_command("secure_file", address, stdout=out)
        return out.getvalue()

    def test_it_moves_the_file_to_the_folder_nginx_refuses(self):
        out = self.run_command(f"https://hub.example{default_storage.url(self.name)}?x=1")
        self.assertFalse(default_storage.exists(self.name))
        kept_as = out.splitlines()[0].removeprefix("Moved to private storage as ")
        self.assertTrue(kept_as.startswith("commerce/downloads/legal-hold/creators/media/a b"), kept_as)
        with storages["paid_files"].open(kept_as) as file:
            self.assertEqual(file.read(), b"evidence")
        self.assertIn("SHA-256", ModerationEvent.objects.get(event_type="file_secured").detail)

    def test_deleting_the_item_afterwards_keeps_the_evidence(self):
        item = make_media_item(make_creator(), file=self.name)
        kept_as, _ = secure_file(self.name)
        with self.captureOnCommitCallbacks(execute=True):
            item.delete()
        self.assertTrue(storages["paid_files"].exists(kept_as))

    def test_wrong_addresses_are_refused(self):
        private = storages["paid_files"].save("commerce/downloads/song.mp3", ContentFile(b"x"))
        for address in ("/media/nope.jpg", "", "/", "/media/../manage.py", f"/media/{private}"):
            with self.assertRaises(CommandError, msg=address):
                self.run_command(address)
        self.assertTrue(default_storage.exists(self.name))
