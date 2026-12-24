"""The feedback button, form, and admin list."""

from datetime import timedelta

from django.core import mail
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from apps.core.models import Feedback, FeedbackTag, Report
from apps.core.tasks import prune_old_data
from apps.creators.tests.helpers import make_user

HTMX = {"HTTP_HX_REQUEST": "true"}


class FeedbackTestCase(TestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)

    def send(self, htmx=True, **data):
        data = {"feedback_type": "bug", "body": "The map is blank", **data}
        return self.client.post(
            reverse("submit_feedback"), data, HTTP_USER_AGENT="TestBrowser/1", **(HTMX if htmx else {}),
        )


class FeedbackButtonTest(FeedbackTestCase):
    marker = 'aria-label="Give feedback"'

    @override_settings(FEEDBACK_BUTTON=True)
    def test_shown_when_on(self):
        self.assertContains(self.client.get(reverse("events:listing")), self.marker)

    @override_settings(FEEDBACK_BUTTON=False)
    def test_hidden_when_off(self):
        self.assertNotContains(self.client.get(reverse("events:listing")), self.marker)

    def test_form_loads_into_the_panel(self):
        r = self.client.get(reverse("submit_feedback"), **HTMX)
        self.assertTemplateUsed(r, "core/_feedback_form.html")
        self.assertContains(r, "Search and map")
        self.assertContains(r, 'name="email"')

    def test_members_are_not_asked_for_an_email(self):
        self.client.force_login(make_user())
        self.assertNotContains(self.client.get(reverse("submit_feedback"), **HTMX), 'name="email"')

    def test_opening_the_address_directly_goes_to_the_feedback_page(self):
        self.assertRedirects(
            self.client.get(reverse("submit_feedback")), "/feedback/", fetch_redirect_response=False,
        )


class SendFeedbackTest(FeedbackTestCase):
    @override_settings(HUB_VERSION="0.1.0-rc.4")
    def test_everything_is_recorded(self):
        user, tag = make_user(), FeedbackTag.objects.get(name="Events")
        self.client.force_login(user)
        r = self.send(tags=[tag.pk], page_url="/map/?q=oil", window_size="390x844")
        self.assertContains(r, "Thank you")
        f = Feedback.objects.get()
        self.assertEqual(
            (f.reporter, f.kind, f.body, f.page_url, f.window_size, f.browser, f.version, f.status),
            (user, "bug", "The map is blank", "/map/?q=oil", "390x844", "TestBrowser/1", "0.1.0-rc.4", "new"),
        )
        self.assertEqual(list(f.tags.all()), [tag])
        self.assertFalse(Report.objects.exists())

    def test_visitor_can_leave_an_email(self):
        self.send(email="anon@example.com")
        f = Feedback.objects.get()
        self.assertIsNone(f.reporter)
        self.assertEqual(f.contact, "anon@example.com")

    def test_mistakes_keep_what_was_typed(self):
        r = self.send(email="not an email")
        self.assertContains(r, "The map is blank")
        self.assertContains(r, "valid email")
        self.assertContains(self.send(body=" "), "Please describe your feedback.")
        self.assertFalse(Feedback.objects.exists())

    def test_feedback_page_works_without_htmx(self):
        r = self.send(htmx=False, body="")
        self.assertRedirects(r, "/feedback/", fetch_redirect_response=False)
        self.assertFalse(Feedback.objects.exists())
        r = self.send(htmx=False)
        self.assertRedirects(r, "/feedback/", fetch_redirect_response=False)
        self.assertEqual(Feedback.objects.count(), 1)

    def test_details_from_the_page_are_checked_but_never_block(self):
        for url in ("https://evil.example/", "//evil.example/", "/\\evil.example/", "javascript:alert(1)"):
            self.send(page_url=url, window_size="<b>")
        self.assertEqual(Feedback.objects.count(), 4)
        self.assertEqual(set(Feedback.objects.values_list("page_url", "window_size")), {("", "")})

    def test_admin_only_tags_are_not_offered_or_accepted(self):
        tag = FeedbackTag.objects.create(name="Internal", show_on_form=False)
        self.assertNotContains(self.client.get(reverse("submit_feedback"), **HTMX), "Internal")
        self.send(tags=[tag.pk])
        self.assertFalse(Feedback.objects.exists())

    def test_members_on_one_network_are_counted_separately(self):
        for _ in range(2):
            self.client.force_login(make_user())
            for _ in range(4):
                self.send()
        self.assertEqual(Feedback.objects.count(), 8)

    @override_settings(ADMINS=[("Admin", "admin@example.com")], WAGTAILADMIN_BASE_URL="https://hub.example")
    def test_admins_are_emailed_working_links(self):
        self.send(page_url="/map/", tags=[FeedbackTag.objects.get(name="Events").pk])
        body = mail.outbox[0].body
        self.assertIn("The map is blank", body)
        self.assertIn("Tags: Events", body)
        self.assertIn("https://hub.example/map/", body)
        self.assertIn(f"https://hub.example/django-admin/core/feedback/{Feedback.objects.get().pk}/", body)


class FeedbackAdminTest(FeedbackTestCase):
    def setUp(self):
        super().setUp()
        staff = make_user()
        staff.is_staff = staff.is_superuser = True
        staff.save()
        self.client.force_login(staff)
        self.feedback = Feedback.objects.create(body="<b>Broken</b>", page_url="/map/", kind="bug")

    def test_list_and_detail(self):
        r = self.client.get(reverse("admin:core_feedback_changelist"), {"status__exact": "new"})
        self.assertContains(r, "&lt;b&gt;Broken&lt;/b&gt;")
        self.assertContains(r, '<a href="/map/">/map/</a>')
        r = self.client.get(reverse("admin:core_feedback_change", args=[self.feedback.pk]))
        self.assertContains(r, "&lt;b&gt;Broken&lt;/b&gt;")

    def test_dashboard_shows_new_feedback(self):
        self.assertContains(self.client.get(reverse("admin_dashboard")), "New Feedback")
        self.assertContains(self.client.get(reverse("admin_dashboard")), str(self.feedback.pk))

    def test_closing_starts_the_clock_and_reopening_stops_it(self):
        def act(action):
            self.client.post(reverse("admin:core_feedback_changelist"), {
                "action": action, "_selected_action": [self.feedback.pk],
            })
            self.feedback.refresh_from_db()

        act("mark_done")
        self.assertEqual(self.feedback.status, "done")
        self.assertIsNotNone(self.feedback.closed_at)
        act("mark_planned")
        self.assertIsNone(self.feedback.closed_at)

    def test_only_old_closed_feedback_is_deleted(self):
        long_ago = timezone.now() - timedelta(days=400)
        Feedback.objects.update(created_at=long_ago)
        old = Feedback.objects.create(body="old", status="done")
        Feedback.objects.filter(pk=old.pk).update(closed_at=long_ago)
        recent = Feedback.objects.create(body="recent", status="done")
        prune_old_data()
        self.assertEqual(set(Feedback.objects.all()), {self.feedback, recent})

    def test_deleting_an_account_removes_the_name(self):
        user = make_user()
        f = Feedback.objects.create(body="mine", reporter=user)
        user.delete()
        f.refresh_from_db()
        self.assertEqual((f.reporter, f.contact), (None, ""))
