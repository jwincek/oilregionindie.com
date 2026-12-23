"""
Tests for apps.hub.views — global search and the admin dashboard.
"""

from unittest import skipUnless

from django.db import connection
from django.test import TestCase, override_settings
from django.urls import reverse
from wagtail.search.models import IndexEntry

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


# On SQLite the index finds nothing here and search uses partial matches.
postgres_only = skipUnless(connection.vendor == "postgresql", "needs PostgreSQL ranking")


class PostSearchTest(TestCase):
    def setUp(self):
        self.author = make_user()

    def post(self, title, body="Nothing here", **kwargs):
        return CommunityPost.objects.create(
            author=self.author, title=title, body=body, **kwargs)

    def search(self, query):
        r = self.client.get(reverse("search"), {"q": query})
        return [p.title for p in r.context["results"]["posts"]]

    @postgres_only
    def test_words_need_not_be_adjacent(self):
        self.post("Drummer wanted", "Weekly gig in Franklin")
        self.post("Drummer available")
        self.assertEqual(self.search("franklin drummer"), ["Drummer wanted"])

    @postgres_only
    def test_partial_words_still_match_after_whole_words(self):
        self.post("Guitar lessons")
        self.post("Vintage guitars for sale")
        self.assertEqual(
            self.search("guitar"), ["Guitar lessons", "Vintage guitars for sale"])

    @postgres_only
    def test_title_match_ranks_above_newer_body_match(self):
        self.post("Bassist wanted")
        self.post("Weekend notes", "We talked about a bassist and other things")
        self.assertEqual(self.search("bassist"), ["Bassist wanted", "Weekend notes"])

    @postgres_only
    def test_words_split_between_title_and_body_rank_well(self):
        self.post("Drummer wanted", "Weekly gig in Franklin")
        self.post("Weekend notes", "Saw a drummer in Franklin")
        self.assertEqual(
            self.search("franklin drummer"), ["Drummer wanted", "Weekend notes"])

    @postgres_only
    def test_punctuation_between_words_is_ignored(self):
        self.post("Rock and roll night")
        self.assertEqual(self.search("rock & roll"), ["Rock and roll night"])

    def test_replies_are_not_listed_or_indexed(self):
        parent = self.post("Question")
        reply = self.post("", "Theremin answer", parent=parent)
        self.assertEqual(self.search("theremin"), [])
        self.assertFalse(IndexEntry.objects.filter(object_id=str(reply.pk)).exists())

    def test_edits_update_the_index(self):
        post = self.post("Old zither", "x")
        post.title = "New ocarina"
        post.save()
        self.assertEqual(self.search("zither"), [])
        self.assertEqual(self.search("ocarina"), ["New ocarina"])

    def test_deleting_the_account_removes_its_posts_from_the_index(self):
        post = self.post("Ephemeral")
        entries = IndexEntry.objects.filter(object_id=str(post.pk))
        self.assertTrue(entries.exists())
        self.author.delete()
        self.assertFalse(entries.exists())

    def test_posts_missing_from_the_index_are_still_found(self):
        self.post("Unindexed kazoo")
        IndexEntry.objects.all().delete()
        self.assertEqual(self.search("kazoo"), ["Unindexed kazoo"])

    def test_odd_input_does_not_crash(self):
        self.post("Plain")
        for query in ('"', "*", "a & | b", "'; --", "(", "%", "NOT", ":*", "a:b", "x'y", "word " * 500):
            with self.subTest(query=query):
                self.assertEqual(
                    self.client.get(reverse("search"), {"q": query}).status_code, 200)

    @override_settings(FEATURE_COMMUNITY=False)
    def test_posts_are_left_out_when_community_is_off(self):
        self.post("Hidden")
        r = self.client.get(reverse("search"), {"q": "Hidden"})
        self.assertEqual(r.context["total"], 0)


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
