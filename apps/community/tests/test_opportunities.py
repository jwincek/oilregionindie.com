"""The Opportunities board: who can post, what shows, and when it goes away."""

from datetime import timedelta
from unittest import mock

from django.contrib import admin
from django.core import mail
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from apps.community.admin import OpportunityAdmin
from apps.community.forms import CommunityPostForm
from apps.community.models import CommunityPost, Opportunity
from apps.community.opportunities import needs_review
from apps.core.models import BlockedWord, Notification, Report
from apps.core.suspension import set_suspended
from apps.creators.tests.helpers import make_creator, make_user

BOARD = "/opportunities/"


def day(offset):
    return timezone.localdate() + timedelta(days=offset)


def make_opportunity(**kwargs):
    kwargs.setdefault("posted_by", None)
    kwargs["posted_by"] = kwargs["posted_by"] or make_user()
    values = {
        "kind": "call", "title": "Mural wanted", "organization": "Town Hall", "area": "Oil City, PA",
        "description": "Paint it.", "pays": "yes", "pay": "$500", "has_fee": "no",
        "apply_url": "https://example.org/apply", "deadline": day(10), "status": "published",
    }
    return Opportunity.objects.create(**{**values, **kwargs})


def old_user():
    return make_user(date_joined=timezone.now() - timedelta(days=30))


class Base(TestCase):
    def data(self, **changes):
        return {
            "kind": "gig", "title": "Fiddler needed", "organization": "Town Hall", "area": "Anywhere",
            "description": "One evening.", "pays": "yes", "pay": "$200", "has_fee": "no", "fee": "",
            "apply_url": "https://example.org/apply", "apply_email": "", "deadline": day(5).isoformat(),
            **changes,
        }

    def post(self, user, **changes):
        self.client.force_login(user)
        return self.client.post(reverse("opportunities:create"), self.data(**changes))


class BoardTest(Base):
    def titles(self, path=BOARD):
        return [o.title for o in self.client.get(path).context["opportunities"]]

    def test_soonest_deadline_first_and_only_open_ones(self):
        make_opportunity(title="Later", deadline=day(20))
        make_opportunity(title="Today", deadline=day(0))
        make_opportunity(title="Yesterday", deadline=day(-1))
        make_opportunity(title="Filled", closed_early=True)
        make_opportunity(title="Waiting", status="waiting")
        make_opportunity(title="Declined", status="declined")
        self.assertEqual(self.titles(), ["Today", "Later"])

    def test_filter_by_type(self):
        make_opportunity(title="Call")
        make_opportunity(title="Grant", kind="grant")
        self.assertEqual(self.titles(BOARD + "?kind=grant"), ["Grant"])
        self.assertEqual(len(self.titles(BOARD + "?kind=nonsense")), 2)

    def test_closed_link_still_works_and_says_so(self):
        for item in (make_opportunity(deadline=day(-1)), make_opportunity(closed_early=True)):
            response = self.client.get(item.get_absolute_url())
            self.assertContains(response, ">Closed<")
            self.assertContains(response, 'og:description" content="Closed. ')
            self.assertNotContains(response, "https://example.org/apply")
            self.assertNotContains(response, "Copy as a post")

    def test_visitors_see_terms_and_can_share(self):
        item = make_opportunity(title='"Big" & bold', pays="no", pay="Lunch", has_fee="yes", fee="$20 per entry")
        response = self.client.get(item.get_absolute_url())
        self.assertContains(response, "Unpaid (Lunch)")
        self.assertContains(response, "$20 per entry")
        self.assertContains(response, 'x-data="shareButton"', count=1)
        text = response.context["post_text"]
        for part in ('"Big" & bold', "Pay: Unpaid (Lunch)", "Cost: $20 per entry", item.deadline_text, item.get_absolute_url()):
            self.assertIn(part, text)
        self.assertContains(response, "&quot;Big&quot; &amp; bold")

    def test_hidden_ones_are_only_for_the_poster_and_admins(self):
        poster = make_user()
        for status in ("waiting", "declined"):
            item = make_opportunity(posted_by=poster, status=status)
            for user, code in ((None, 404), (make_user(), 404), (poster, 200), (make_user(is_staff=True), 200)):
                self.client.logout()
                if user:
                    self.client.force_login(user)
                response = self.client.get(item.get_absolute_url())
                self.assertEqual(response.status_code, code)
                if code == 200:
                    self.assertNotContains(response, "shareButton")

    def test_suspended_people_are_hidden(self):
        item = make_opportunity()
        set_suspended(item.posted_by.profile, True)
        self.assertEqual(self.titles(), [])
        self.assertEqual(self.client.get(item.get_absolute_url()).status_code, 404)
        set_suspended(item.posted_by.profile, False)
        self.assertEqual(self.titles(), ["Mural wanted"])

    def test_search_finds_open_ones(self):
        make_opportunity(title="Zither player")
        make_opportunity(title="Zither maker", deadline=day(-1))
        found = self.client.get(reverse("search"), {"q": "zither"}).context["results"]["opportunities"]
        self.assertEqual([o.title for o in found], ["Zither player"])

    def test_sitemap_lists_open_ones(self):
        shown, closed = make_opportunity(), make_opportunity(closed_early=True)
        response = self.client.get("/sitemap.xml")
        self.assertContains(response, shown.get_absolute_url())
        self.assertNotContains(response, closed.get_absolute_url())

    def test_report(self):
        item = make_opportunity()
        self.client.force_login(make_user())
        self.assertContains(self.client.get(item.get_absolute_url()), 'value="opportunity"')
        self.client.post(reverse("report_content"), {
            "content_type": "opportunity", "content_id": item.pk, "reason": "Scam", "content_url": item.get_absolute_url()})
        self.assertEqual(Report.objects.get().content_type, "opportunity")

    def test_roundup_is_for_staff(self):
        for n in range(6):
            make_opportunity(title=f"Call {n}", deadline=day(n))
        url = reverse("opportunities:roundup")
        self.assertEqual(self.client.get(url).status_code, 302)
        self.client.force_login(make_user())
        self.assertEqual(self.client.get(url).status_code, 403)
        self.client.force_login(make_user(is_staff=True))
        text = self.client.get(url).context["post_text"]
        self.assertIn("5 opportunities", text)
        self.assertIn("Call 4", text)
        self.assertNotIn("Call 5", text)
        self.assertTrue(text.endswith("/opportunities/"))


@override_settings(ADMINS=[("Boss", "boss@example.com")])
class PostingTest(Base):
    def test_signing_in_is_needed(self):
        self.assertEqual(self.client.get(reverse("opportunities:create")).status_code, 302)

    def test_established_account_publishes_at_once(self):
        response = self.post(old_user())
        item = Opportunity.objects.get()
        self.assertRedirects(response, item.get_absolute_url())
        self.assertEqual(item.status, "published")
        self.assertEqual(mail.outbox, [])

    def test_new_account_waits_until_approved(self):
        user = make_user()
        self.post(user, title="Fiddler\u2028needed")
        item = Opportunity.objects.get()
        self.assertEqual(item.status, "waiting")
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn(f"/community/opportunity/{item.pk}/change/", mail.outbox[0].body)
        # Editing, or the account getting older, doesn't skip the wait.
        user.date_joined = timezone.now() - timedelta(days=30)
        user.save()
        self.client.post(reverse("opportunities:edit", args=[item.pk]), self.data())
        item.refresh_from_db()
        self.assertEqual((item.status, len(mail.outbox)), ("waiting", 1))

        self.client.force_login(make_user(is_staff=True, is_superuser=True))
        self.assertContains(self.client.get(reverse("admin_dashboard")), "Opportunities from new accounts")
        self.client.post(reverse("admin:community_opportunity_changelist"), {
            "action": "approve_waiting", "_selected_action": [item.pk]})
        item.refresh_from_db()
        self.assertEqual(item.status, "published")
        self.assertIn("approved and is now public", Notification.objects.get(recipient=user).message)

    def test_vouched_for_newcomers_do_not_wait(self):
        self.assertTrue(needs_review(make_user()))
        self.assertFalse(needs_review(make_creator().user))
        self.assertFalse(needs_review(make_opportunity().posted_by))
        self.assertTrue(needs_review(make_opportunity(status="declined").posted_by))

    def test_turned_down_one_waits_again_after_an_edit(self):
        user = old_user()
        item = make_opportunity(posted_by=user, status="waiting")
        model_admin = OpportunityAdmin(Opportunity, admin.site)
        with mock.patch.object(model_admin, "message_user"):
            model_admin.decline_waiting(None, Opportunity.objects.all())
        self.assertIn("wasn't approved", Notification.objects.get(recipient=user).message)
        self.client.force_login(user)
        self.client.post(reverse("opportunities:edit", args=[item.pk]), self.data())
        item.refresh_from_db()
        self.assertEqual(item.status, "waiting")

    def test_what_the_form_refuses(self):
        BlockedWord.objects.create(word="slurp")
        user = old_user()
        for changes, field in (
            ({"deadline": day(-1).isoformat()}, "deadline"),
            ({"deadline": day(400).isoformat()}, "deadline"),
            ({"pays": ""}, "pays"), ({"pay": ""}, "pay"), ({"has_fee": ""}, "has_fee"),
            ({"has_fee": "yes"}, "fee"), ({"apply_url": ""}, "apply_url"),
            ({"apply_url": "javascript:alert(1)"}, "apply_url"),
            ({"title": "slurp"}, "title"), ({"organization": "slurp"}, "organization"),
            ({"description": "slurp"}, "description"), ({"pay": "slurp"}, "pay"),
        ):
            with self.subTest(**changes):
                self.assertIn(field, self.post(user, **changes).context["form"].errors)
        self.assertFalse(Opportunity.objects.exists())
        self.post(user, apply_url="", apply_email="art@example.org", pays="no", pay="", fee="ignored")
        self.assertEqual(Opportunity.objects.get().fee, "")

    def test_a_link_does_not_need_https(self):
        self.post(old_user(), apply_url="example.org/apply")
        self.assertEqual(Opportunity.objects.get().apply_url, "https://example.org/apply")

    def test_limits(self):
        user = make_user()
        self.post(user)
        self.assertContains(self.post(user), "already posted one with this title")
        self.post(user, title="Two")
        self.post(user, title="Three")
        self.assertContains(self.post(user, title="Four"), "posted several today")
        self.assertEqual(Opportunity.objects.count(), 3)

    def test_only_the_poster_can_change_it(self):
        item = make_opportunity()
        for user in (make_user(), make_user(is_staff=True)):
            self.client.force_login(user)
            for name in ("edit", "toggle_closed", "delete"):
                url = reverse(f"opportunities:{name}", args=[item.pk])
                self.assertEqual(self.client.post(url, self.data()).status_code, 403)
        self.client.force_login(item.posted_by)
        close = reverse("opportunities:toggle_closed", args=[item.pk])
        for closed in (True, False):
            self.client.post(close)
            item.refresh_from_db()
            self.assertEqual(item.closed_early, closed)
        self.client.post(reverse("opportunities:delete", args=[item.pk]))
        self.assertFalse(Opportunity.objects.exists())

    def test_a_failed_edit_keeps_the_page_heading_and_link(self):
        item = make_opportunity()
        self.client.force_login(item.posted_by)
        response = self.client.post(reverse("opportunities:edit", args=[item.pk]), self.data(title=""))
        self.assertContains(response, "Edit Opportunity")


class OldPostLabelTest(TestCase):
    def test_new_posts_cannot_use_it_but_old_ones_keep_it(self):
        old = CommunityPost(post_type="opportunity", body="b")
        for form, offered in ((CommunityPostForm(), False), (CommunityPostForm(instance=old), True)):
            values = [value for value, _ in form.fields["post_type"].choices]
            self.assertEqual("opportunity" in values, offered)
