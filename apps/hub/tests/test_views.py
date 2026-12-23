"""
Tests for apps.hub.views — global search and the admin dashboard.
"""

from django.test import TestCase
from django.urls import reverse

from apps.community.models import CommunityPost
from apps.creators.tests.helpers import make_creator, make_user
from apps.events.tests.helpers import make_event
from apps.venues.tests.helpers import make_venue


# ---------------------------------------------------------------------------
# Global search
# ---------------------------------------------------------------------------


class SearchViewTest(TestCase):
    def test_empty_query_renders_with_empty_results(self):
        r = self.client.get(reverse("search"))
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.context["total"], 0)
        self.assertEqual(r.context["query"], "")

    def test_finds_creator_by_display_name(self):
        make_creator(user=make_user(), display_name="Querystring Quartet")
        r = self.client.get(reverse("search"), {"q": "Querystring"})
        self.assertGreaterEqual(len(r.context["results"]["creators"]), 1)
        self.assertGreaterEqual(r.context["total"], 1)

    def test_finds_venue_by_name(self):
        make_venue(user=make_user(), name="Singular Stage")
        r = self.client.get(reverse("search"), {"q": "Singular"})
        self.assertGreaterEqual(len(r.context["results"]["venues"]), 1)

    def test_finds_event_by_title(self):
        make_event(title="Uniquely Titled Concert")
        r = self.client.get(reverse("search"), {"q": "Uniquely Titled"})
        self.assertGreaterEqual(len(r.context["results"]["events"]), 1)

    def test_finds_community_post(self):
        CommunityPost.objects.create(
            author=make_user(),
            title="Rare-word post",
            body="Some body",
        )
        r = self.client.get(reverse("search"), {"q": "Rare-word"})
        self.assertGreaterEqual(len(r.context["results"]["posts"]), 1)


# ---------------------------------------------------------------------------
# Admin dashboard
# ---------------------------------------------------------------------------


class AdminDashboardViewTest(TestCase):
    def test_login_required(self):
        r = self.client.get(reverse("admin_dashboard"))
        self.assertEqual(r.status_code, 302)

    def test_non_staff_user_gets_403(self):
        self.client.force_login(make_user())
        r = self.client.get(reverse("admin_dashboard"))
        self.assertEqual(r.status_code, 403)

    def test_staff_user_sees_metrics(self):
        staff = make_user()
        staff.is_staff = True
        staff.save()
        self.client.force_login(staff)
        r = self.client.get(reverse("admin_dashboard"))
        self.assertEqual(r.status_code, 200)
        # Context must expose the metric dictionary the template reads.
        self.assertIn("metrics", r.context)
        self.assertIn("total_users", r.context["metrics"])
        self.assertIn("open_reports", r.context["metrics"])
