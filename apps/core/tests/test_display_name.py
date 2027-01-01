"""The name people see, and how soon they can post again."""

from datetime import timedelta

from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from apps.community.models import CommunityPost
from apps.core.models import BlockedWord, Report
from apps.core.throttle import time_to_wait
from apps.creators.tests.helpers import make_creator, make_user
from apps.venues.tests.helpers import make_venue


@override_settings(WAGTAIL_SITE_NAME="Example Hub")
class DisplayNameTest(TestCase):
    def setUp(self):
        self.user = make_user(username="ann_1987")
        self.client.force_login(self.user)

    def save(self, name, **data):
        response = self.client.post(reverse("preferences"), {"display_name": name, **data}, follow=True)
        self.user.profile.refresh_from_db()
        return response

    def test_it_replaces_the_username_on_posts(self):
        post = CommunityPost.objects.create(author=self.user, title="Hi", body="Hello")
        self.assertContains(self.client.get(post.get_absolute_url()), "ann_1987")
        self.save("  Ann \u200b  Example ", email_digest="1")
        self.assertEqual(self.user.profile.display_name, "Ann Example")
        self.assertTrue(self.user.profile.email_digest)
        page = self.client.get(post.get_absolute_url())
        self.assertContains(page, "Ann Example")
        self.assertNotContains(page, "ann_1987")
        self.save("")
        self.assertEqual(self.user.profile.get_display_name(), "ann_1987")

    def test_names_that_are_refused(self):
        make_user(username="Bob")
        make_user(username="dee@example.com")
        other = make_user(username="c1")
        other.profile.display_name = "Cleo"
        other.profile.save()
        BlockedWord.objects.create(word="badword")
        for name, reason in (
            ("bob", "Someone else goes by"), ("cleo", "Someone else goes by"), ("C\u200bleo", "Someone else goes by"), ("Cleo.", "Someone else goes by"),
            ("dee", "Someone else goes by"),
            ("example hub", "Someone else goes by"), ("ann@example.com", "email address"), ("\u200b", "at least one letter"),
            ("!!!", "at least one letter"), ("x" * 61, "at most 60"), ("Badword", "Badword"),
        ):
            with self.subTest(name=name):
                self.assertContains(self.save(name), reason)
                self.assertEqual(self.user.profile.display_name, "")

    def test_a_public_page_keeps_its_name(self):
        band = make_creator(display_name="The Example Band", publish_status="published")
        make_venue(name="Example Hall", publish_status="published")
        make_creator(display_name="Not Public Yet", publish_status="draft")
        for name in ("the example band", "EXAMPLE HALL", "The Example-Band.", "ExampleHall!"):
            self.assertContains(self.save(name), "already a creator or venue page with this name")
            self.assertEqual(self.user.profile.display_name, "")
        self.save("Not Public Yet")  # refusing it would give a draft away
        self.assertEqual(self.user.profile.display_name, "Not Public Yet")
        band.managers.add(self.user)
        self.save("The Example Band")
        self.assertEqual(self.user.profile.display_name, "The Example Band")

    def test_people_who_run_a_page_can_use_its_name_even_if_another_has_it(self):
        make_creator(user=self.user, display_name="Sam Example", publish_status="published")
        make_creator(display_name="Sam Example", publish_status="published")
        self.save("Sam Example")
        self.assertEqual(self.user.profile.display_name, "Sam Example")

    def test_your_own_username_and_other_scripts_are_fine(self):
        for name in ("Ann_1987", "李小龍", "Zoë O'Neil", "DJ 🎸"):
            self.save(name)
            self.assertEqual(self.user.profile.display_name, name)

    def test_a_name_to_look_at_points_to_the_account(self):
        BlockedWord.objects.create(word="iffy", action="review")
        self.save("Iffy Ann")
        self.assertEqual(self.user.profile.display_name, "Iffy Ann")
        report = Report.objects.get()
        self.assertEqual((report.content_type, report.content_id), ("user", str(self.user.pk)))

    def test_signup_says_the_username_is_public(self):
        self.client.logout()
        self.assertContains(self.client.get(reverse("account_signup")), "Public: it's shown with anything you post")


class TimeToWaitTest(TestCase):
    def setUp(self):
        self.user = make_user()
        self.client.force_login(self.user)

    def posts(self, *ages, **fields):
        for age in ages:
            post = CommunityPost.objects.create(author=self.user, body=f"Post {age}", **fields)
            CommunityPost.objects.filter(pk=post.pk).update(created_at=timezone.now() - timedelta(seconds=age))

    def test_counts_from_the_post_that_has_to_age_out(self):
        window = timedelta(minutes=5)
        self.posts(400, 290, 200, 10)
        for limit, expected in ((1, "5 minutes"), (2, "2 minutes"), (3, "1 minute"), (4, "")):
            self.assertEqual(time_to_wait(CommunityPost, window, limit, author=self.user), expected)

    def test_new_members_get_three_posts_and_are_told_how_long(self):
        for n in range(3):
            self.client.post(reverse("community:create"), {"title": "", "body": f"Hello {n}", "post_type": "discussion"})
        self.assertEqual(CommunityPost.objects.count(), 3)
        page = self.client.post(
            reverse("community:create"), {"title": "", "body": "One more", "post_type": "discussion"})
        self.assertContains(page, "You can post this in 5 minutes")
        self.assertContains(page, "One more</textarea>")
        self.assertEqual(CommunityPost.objects.count(), 3)

    def test_new_members_get_eight_replies(self):
        post = CommunityPost.objects.create(author=make_user(), title="Hi", body="Hello")
        for n in range(8):
            self.client.post(reverse("community:reply", args=[post.pk]), {"body": f"Reply {n}"})
        page = self.client.post(reverse("community:reply", args=[post.pk]), {"body": "Ninth"})
        self.assertEqual(post.replies.count(), 8)
        self.assertContains(page, "You can send this in 5 minutes")
        self.assertContains(page, "Ninth</textarea>")
