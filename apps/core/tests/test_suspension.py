"""Suspending someone hides their content, and lifting it brings that back."""

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from apps.commerce.tests.helpers import make_product
from apps.community.models import CommunityPost
from apps.core.models import ModerationEvent
from apps.core.suspension import set_suspended
from apps.creators.tests.helpers import make_creator, make_user
from apps.events.models import Endorsement
from apps.events.tests.helpers import make_event, make_event_slot
from apps.venues.tests.helpers import make_venue


class SuspensionTest(TestCase):
    def setUp(self):
        self.user = make_user()
        self.creator = make_creator(user=self.user, display_name="Zebra Act")
        self.venue = make_venue(user=self.user, name="Zebra Hall")
        self.event = make_event(created_by=self.user, title="Zebra Night")
        self.post = CommunityPost.objects.create(author=self.user, title="Zebra post", body="b")
        self.product = make_product(creator=self.creator, title="Zebra Tee")

        self.other_post = CommunityPost.objects.create(author=make_user(), title="Fine", body="b")
        self.reply = CommunityPost.objects.create(
            author=self.user, parent=self.other_post, body="Zebra reply")
        self.other_venue = make_venue(name="Quiet Hall")
        Endorsement.objects.create(
            creator=self.creator, venue=self.other_venue, author=self.user, body="Zebra praise")
        self.other_event = make_event(title="Other Night")
        make_event_slot(self.other_event, self.creator)

    def suspend(self, suspended=True):
        self.user.profile.refresh_from_db()
        return set_suspended(self.user.profile, suspended)

    def pages(self):
        """{address: whether it shows anything of theirs}"""
        lists = ["/", reverse("creators:directory"), reverse("venues:directory"),
                 reverse("events:listing"), reverse("events:calendar"), "/map/",
                 "/search/?q=zebra", reverse("community:index"), "/sitemap.xml",
                 "/feeds/events/", reverse("events_calendar"),
                 self.other_venue.get_absolute_url(), self.other_event.get_absolute_url(),
                 reverse("community:detail", args=[self.other_post.pk])]
        shown = {}
        for url in lists:
            response = self.client.get(url, follow=True)
            self.assertEqual(response.status_code, 200, url)
            # Search repeats the query, so look for what it found.
            text = response.content.decode().lower().replace("q=zebra", "")
            shown[url] = any(name in text for name in (
                "zebra act", "zebra hall", "zebra night", "zebra post", "zebra-",
                "zebra reply", "zebra praise"))
        return shown

    def own_pages(self):
        return [self.creator.get_absolute_url(), self.venue.get_absolute_url(),
                self.event.get_absolute_url(), self.product.get_absolute_url(),
                reverse("community:detail", args=[self.post.pk])]

    def test_hides_everything_and_restores_it(self):
        before = self.pages()
        # Guards the test itself: these must show the content to begin with.
        for url in ("/search/?q=zebra", reverse("events:listing"), reverse("community:index"),
                    self.other_venue.get_absolute_url(), self.other_event.get_absolute_url(),
                    reverse("community:detail", args=[self.other_post.pk])):
            self.assertTrue(before[url], url)

        self.assertTrue(self.suspend())
        self.assertEqual([url for url, shown in self.pages().items() if shown], [])
        for url in self.own_pages():
            self.assertEqual(self.client.get(url).status_code, 404, url)

        self.suspend(False)
        self.assertEqual(self.pages(), before)
        for url in self.own_pages():
            self.assertEqual(self.client.get(url).status_code, 200, url)

    def test_lifting_does_not_publish_what_was_already_hidden(self):
        draft = make_event(created_by=self.user, title="Draft", is_published=False)
        self.venue.publish_status = "suppressed"
        self.venue.save()
        self.suspend()
        self.suspend(False)
        draft.refresh_from_db()
        self.venue.refresh_from_db()
        self.assertFalse(draft.is_published)
        self.assertEqual(self.venue.publish_status, "suppressed")

    def test_other_people_are_unaffected(self):
        self.suspend()
        for page in (self.other_venue.get_absolute_url(), self.other_event.get_absolute_url()):
            self.assertEqual(self.client.get(page).status_code, 200)

    def test_an_event_someone_republished_is_theirs_to_unpublish(self):
        self.suspend()
        self.event.refresh_from_db()
        for published in (True, False):
            self.event.is_published = published
            self.event.save()
        self.suspend(False)
        self.event.refresh_from_db()
        self.assertFalse(self.event.is_published)

    def test_repeating_it_changes_nothing(self):
        self.suspend()
        self.assertFalse(self.suspend())
        self.assertEqual(list(ModerationEvent.objects.values_list("event_type", flat=True)),
                         ["account_suspended"])


class SuspensionAdminTest(TestCase):
    def setUp(self):
        self.admin = get_user_model().objects.create_superuser("boss", "boss@example.com", "pw")
        self.client.force_login(self.admin)
        self.event = make_event(title="Zebra Night")
        self.profile = self.event.created_by.profile

    def published(self):
        self.event.refresh_from_db()
        return self.event.is_published

    def test_actions(self):
        url = reverse("admin:core_userprofile_changelist")
        for action, expected in (("suspend_users", False), ("unsuspend_users", True)):
            self.client.post(url, {"action": action, "_selected_action": [self.profile.pk]})
            self.assertEqual(self.published(), expected)
        self.assertEqual(
            set(ModerationEvent.objects.values_list("event_type", "actor")),
            {("account_suspended", self.admin.pk), ("account_restored", self.admin.pk)})

    def test_checkbox_on_the_edit_page(self):
        url = reverse("admin:core_userprofile_change", args=[self.profile.pk])
        for data, expected in (({"is_suspended": "on"}, False), ({}, True)):
            response = self.client.post(url, {"email_digest": "on", **data})
            self.assertEqual(response.status_code, 302)
            self.assertEqual(self.published(), expected)
