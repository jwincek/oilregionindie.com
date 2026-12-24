"""An admin's daily work in the Django admin."""
from django.contrib.auth import get_user_model
from django.core import mail
from django.test import TestCase
from django.urls import reverse

from apps.core.models import Notification, Report, UserProfile
from apps.creators.tests.helpers import make_creator, make_user


class ModerationAdminTest(TestCase):
    def setUp(self):
        self.admin = get_user_model().objects.create_superuser("boss", "boss@example.com", "pw")
        self.client.force_login(self.admin)

    def act(self, model, action, *objects):
        return self.client.post(reverse(f"admin:{model}_changelist"), {
            "action": action, "_selected_action": [str(o.pk) for o in objects],
        }, follow=True)

    def edit(self, obj, **changes):
        """Save an edit page as a browser would, with only these changes."""
        url = reverse(f"admin:{obj._meta.app_label}_{obj._meta.model_name}_change", args=[obj.pk])
        page = self.client.get(url)
        data = {}
        forms = [page.context["adminform"].form]
        for formset in page.context["inline_admin_formsets"]:
            forms += [formset.formset.management_form, *formset.formset.forms]
        for form in forms:
            for field in form:
                value = field.value()
                if value is not None and value is not False and value != "":
                    data[field.html_name] = value
        data.update(changes)
        r = self.client.post(url, data)
        self.assertEqual(r.status_code, 302, getattr(r, "context", None) and r.context["errors"])
        obj.refresh_from_db()

    def make_report(self, **kwargs):
        fields = {"content_type": "event", "content_id": "x", "reason": "It is fake",
                  "content_url": "/events/x/", "reporter": self.admin}
        return Report.objects.create(**{**fields, **kwargs})

    def test_approve_leaves_drafts_and_hidden_profiles_alone(self):
        waiting = make_creator(display_name="Waiting", publish_status="pending")
        draft = make_creator(display_name="Draft", publish_status="draft")
        removed = make_creator(display_name="Removed", publish_status="suppressed")
        seeded = make_creator(display_name="Seeded", publish_status="draft")
        seeded.user = None
        seeded.save()
        profiles = (waiting, draft, removed, seeded)
        r = self.act("creators_creatorprofile", "approve_profiles", *profiles)
        self.assertContains(r, "Approved 2 waiting profile(s).")
        for profile in profiles:
            profile.refresh_from_db()
        self.assertEqual([p.publish_status for p in profiles],
                         ["published", "draft", "suppressed", "published"])

    def test_owner_is_told_when_a_profile_is_sent_back(self):
        profile = make_creator(publish_status="pending")
        self.edit(profile, publish_status="draft")
        self.assertEqual(profile.publish_status, "draft")
        self.assertIn("submit it again", Notification.objects.get(recipient=profile.user).message)
        self.assertEqual(mail.outbox[-1].to, [profile.user.email])
        self.client.force_login(profile.user)
        self.assertNotContains(self.client.get(reverse("notifications")), "Profile Approved")

    def test_report_list_says_what_was_reported(self):
        self.make_report()
        r = self.client.get(reverse("admin:core_report_changelist"))
        self.assertContains(r, "It is fake")
        self.assertContains(r, 'href="/events/x/"')

    def test_only_pages_on_this_site_are_linked(self):
        for url in ("javascript:alert(1)", "//evil.example/", "https://evil.example/", "/\\evil.example"):
            report = self.make_report(content_url=url)
            for page in (reverse("admin:core_report_changelist"),
                         reverse("admin:core_report_change", args=[report.pk])):
                with self.subTest(url=url, page=page):
                    self.assertNotContains(self.client.get(page), f'href="{url}')
            report.delete()

    def test_resolving_a_report_either_way_dates_it(self):
        edited, listed = self.make_report(), self.make_report()
        self.edit(edited, status="dismissed")
        self.act("core_report", "mark_action_taken", listed)
        listed.refresh_from_db()
        for report in (edited, listed):
            self.assertIsNotNone(report.resolved_at)
            self.assertEqual(report.history.count(), 2)
        self.edit(edited, status="pending")
        self.assertIsNone(edited.resolved_at)

    def test_suspending_everyone_spares_the_admin(self):
        other = UserProfile.objects.get(user=make_user(username="other"))
        mine = UserProfile.objects.get(user=self.admin)
        self.act("core_userprofile", "suspend_users", other, mine)
        other.refresh_from_db()
        mine.refresh_from_db()
        self.assertTrue(other.is_suspended)
        self.assertFalse(mine.is_suspended)
