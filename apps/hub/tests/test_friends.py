"""Friends, fan pages, and who may see what. Everything private stays private by default."""

from django.contrib.auth.models import AnonymousUser
from django.core.cache import cache
from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from apps.community.models import CommunityPost
from apps.core import friends
from apps.core.models import Friendship, Notification, Report
from apps.core.suspension import set_suspended
from apps.core.theming import invalidate_active_theme_cache
from apps.creators.tests.helpers import make_creator, make_user
from apps.events.friends_going import who_is_going
from apps.events.models import EventRSVP
from apps.events.tests.helpers import make_event
from apps.venues.tests.helpers import make_venue


class FriendsTestCase(TestCase):
    def setUp(self):
        cache.clear()  # the daily limit is counted there, by ids that tests reuse
        self.ann, self.bo = self.person("Ann"), self.person("Bo")
        self.client.force_login(self.ann)

    def person(self, name):
        user = make_user()
        user.profile.display_name = name
        user.profile.save()
        return user

    def befriend(self, a, b):
        friends.ask(a, b)
        friends.accept(b, a)

    def page(self, user):
        return reverse("member_page", args=[user.profile.pk])

    def act(self, user, action):
        return self.client.post(reverse("change_friend", args=[user.profile.pk]), {"action": action}, follow=True)

    def going(self, user, status="going", **kwargs):
        event = make_event(**kwargs)
        EventRSVP.objects.create(event=event, user=user, status=status)
        return event


class AskingTest(FriendsTestCase):
    def test_a_link_leads_to_a_request_that_the_other_person_answers(self):
        link = reverse("add_friend", args=[friends.friend_code(self.bo.profile)])
        self.assertContains(self.client.get(link), "Ask to be friends")
        self.assertFalse(Friendship.objects.exists())
        self.assertContains(self.client.post(link, follow=True), "We asked Bo")
        self.assertFalse(friends.are_friends(self.ann, self.bo))
        self.client.force_login(self.bo)
        self.assertContains(self.client.get("/my-plans/"), "1 new")
        self.assertContains(self.client.get(reverse("friends")), "Ann")
        self.assertContains(self.act(self.ann, "accept"), "now friends")
        self.assertTrue(friends.are_friends(self.ann, self.bo))
        self.assertEqual(
            list(Notification.objects.filter(notification_type="friend").order_by("created_at")
                 .values_list("recipient", "message")),
            [(self.bo.pk, "Ann asked to be friends"), (self.ann.pk, "Bo is now your friend")])

    def test_asking_each_other_is_agreeing(self):
        friends.ask(self.ann, self.bo)
        self.assertIn("now friends", friends.ask(self.bo, self.ann))
        self.assertEqual(Friendship.objects.count(), 1)

    def test_nobody_can_accept_for_someone_else(self):
        friends.ask(self.ann, self.bo)
        self.act(self.bo, "accept")
        self.assertFalse(friends.are_friends(self.ann, self.bo))

    def test_a_declined_request_looks_open_and_cannot_be_repeated(self):
        friends.ask(self.ann, self.bo)
        friends.decline(self.bo, self.ann)
        self.assertEqual(friends.requests_from(self.ann).count(), 1)
        self.act(self.bo, "remove")
        self.assertEqual(friends.requests_from(self.ann).count(), 0)
        self.assertIn("We asked Bo", friends.ask(self.ann, self.bo))
        self.assertEqual(friends.requests_from(self.ann).count(), 1)
        self.assertEqual(friends.requests_to(self.bo).count(), 0)
        self.assertEqual(Notification.objects.filter(recipient=self.bo).count(), 1)
        # The one who declined may change their mind.
        self.assertIn("now friends", friends.ask(self.bo, self.ann))

    def test_removing_a_friend_tells_nobody(self):
        self.befriend(self.ann, self.bo)
        Notification.objects.all().delete()
        self.act(self.bo, "remove")
        self.assertFalse(friends.are_friends(self.bo, self.ann))
        self.assertFalse(Notification.objects.exists())

    def test_a_new_link_stops_the_old_one(self):
        old = reverse("add_friend", args=[friends.friend_code(self.ann.profile)])
        self.client.post(reverse("new_friend_link"))
        self.ann.profile.refresh_from_db()
        self.assertEqual(self.client.get(old).status_code, 404)
        self.assertRedirects(
            self.client.get(reverse("add_friend", args=[self.ann.profile.friend_code])), reverse("friends"))

    def test_daily_limit(self):
        replies = [friends.ask(self.ann, self.person(f"P{n}")) for n in range(11)]
        self.assertIn("try again tomorrow", replies[-1])
        self.assertEqual(Friendship.objects.count(), 10)

    def test_asking_from_a_page_needs_the_page_to_be_shown(self):
        self.assertEqual(self.act(self.bo, "ask").status_code, 404)
        self.bo.profile.has_fan_page = True
        self.bo.profile.save()
        self.assertContains(self.act(self.bo, "ask"), "You asked to be friends")


class WhoCanSeeTest(FriendsTestCase):
    def test_hidden_until_friends_or_turned_on(self):
        self.assertEqual(self.client.get(self.page(self.bo)).status_code, 404)
        self.befriend(self.ann, self.bo)
        self.assertEqual(self.client.get(self.page(self.bo)).status_code, 200)
        friends.remove(self.ann, self.bo)
        self.bo.profile.has_fan_page = True
        self.bo.profile.save()
        self.assertEqual(self.client.get(self.page(self.bo)).status_code, 200)
        self.client.logout()
        self.assertEqual(self.client.get(self.page(self.bo)).status_code, 302)

    def test_only_friends_see_events_and_only_if_shared(self):
        self.going(self.bo, title="Porch Songs")
        self.going(self.bo, "interested", title="Just Interested")
        self.going(self.bo, title="A Draft", is_published=False)
        self.bo.profile.has_fan_page = True
        self.bo.profile.save()
        self.assertNotContains(self.client.get(self.page(self.bo)), "Porch Songs")
        self.befriend(self.ann, self.bo)
        r = self.client.get(self.page(self.bo))
        self.assertContains(r, "Porch Songs")
        self.assertNotContains(r, "Just Interested")
        self.assertNotContains(r, "A Draft")
        self.bo.profile.shares_plans = False
        self.bo.profile.save()
        self.assertNotContains(self.client.get(self.page(self.bo)), "Porch Songs")

    def test_follows_shown_are_public_pages(self):
        self.bo.profile.followed_creators.add(
            make_creator(display_name="Shown Band"), make_creator(display_name="Draft Band", publish_status="draft"))
        self.bo.profile.followed_venues.add(make_venue(name="Shown Hall"))
        self.befriend(self.ann, self.bo)
        r = self.client.get(self.page(self.bo))
        self.assertContains(r, "Shown Band")
        self.assertContains(r, "Shown Hall")
        self.assertNotContains(r, "Draft Band")

    def test_blocking_ends_everything_and_can_be_undone(self):
        self.befriend(self.ann, self.bo)
        self.going(self.bo)
        code = friends.friend_code(self.bo.profile)
        block = reverse("block_member", args=[self.bo.profile.pk])
        self.assertContains(self.client.post(block, follow=True), "You blocked Bo")
        self.assertFalse(Friendship.objects.exists())
        self.assertEqual(self.client.get(reverse("add_friend", args=[code])).status_code, 404)
        self.client.force_login(self.bo)
        self.assertEqual(self.client.get(self.page(self.ann)).status_code, 404)
        self.client.force_login(self.ann)
        self.client.post(block)
        self.assertFalse(self.ann.profile.has_blocked(self.bo))

    def test_blocking_needs_a_page_or_a_request(self):
        block = reverse("block_member", args=[self.bo.profile.pk])
        self.assertEqual(self.client.post(block).status_code, 404)
        friends.ask(self.bo, self.ann)
        self.client.post(block)
        self.assertTrue(self.ann.profile.has_blocked(self.bo))

    def test_suspended_members_disappear(self):
        self.befriend(self.ann, self.bo)
        event = self.going(self.bo)
        set_suspended(self.bo.profile, True)
        self.assertEqual(self.client.get(self.page(self.bo)).status_code, 404)
        self.assertEqual(list(friends.friends_of(self.ann)), [])
        self.assertEqual(who_is_going(self.ann, [event]), {})

    def test_admins_can_open_a_reported_page_without_its_events(self):
        self.going(self.bo, title="Porch Songs")
        self.client.force_login(make_user(is_superuser=True, is_staff=True))
        r = self.client.get(self.page(self.bo))
        self.assertEqual(r.status_code, 200)
        self.assertNotContains(r, "Porch Songs")

    def test_report(self):
        self.befriend(self.ann, self.bo)
        self.client.post(reverse("report_content"), {
            "content_type": "user", "content_id": self.bo.pk, "content_url": self.page(self.bo), "reason": "Rude"})
        self.assertTrue(Report.objects.filter(content_type="user", content_url=self.page(self.bo)).exists())

    def test_post_authors_are_linked_only_if_they_chose_to_be(self):
        post = CommunityPost.objects.create(author=self.bo, title="Hi", body="Hello")
        url = reverse("community:detail", args=[post.pk])
        self.assertNotContains(self.client.get(url), self.page(self.bo))
        self.bo.profile.has_fan_page = True
        self.bo.profile.save()
        self.assertContains(self.client.get(url), self.page(self.bo))
        self.client.logout()
        self.assertNotContains(self.client.get(url), self.page(self.bo))

    def test_preferences(self):
        url = reverse("preferences")
        r = self.client.get(url)
        self.assertFalse(r.context["form"].initial["has_fan_page"])
        self.client.post(url, {"has_fan_page": "1", "bio": "I like porches", "location": "Franklin"})
        self.ann.profile.refresh_from_db()
        self.assertTrue(self.ann.profile.has_fan_page)
        self.assertFalse(self.ann.profile.shares_plans)
        self.assertContains(self.client.get(self.page(self.ann)), "I like porches")


class FriendsGoingTest(FriendsTestCase):
    def test_event_page_and_my_plans(self):
        self.befriend(self.ann, self.bo)
        event = self.going(self.bo, title="Porch Songs")
        EventRSVP.objects.create(event=event, user=self.person("Stranger"), status="going")
        r = self.client.get(event.get_absolute_url())
        self.assertContains(r, "Friends going:")
        self.assertContains(r, self.page(self.bo))
        self.assertNotContains(r, "Stranger")
        self.assertContains(self.client.get("/my-plans/"), "Bo is going")
        r = self.client.post(reverse("events:rsvp", args=[event.slug]), {"status": "going"}, HTTP_HX_REQUEST="true")
        self.assertContains(r, "Friends going:")
        self.assertNotContains(self.client.get("/my-plans/"), "Where your friends are going")
        self.client.logout()
        self.assertNotContains(self.client.get(event.get_absolute_url()), "Friends going:")
        self.assertEqual(who_is_going(AnonymousUser(), [event]), {})

    def test_more_friends_do_not_need_more_queries(self):
        def add(n):
            for number in range(n):
                other = self.person(f"Friend {number}")
                Friendship.objects.create(from_user=other, to_user=self.ann, accepted_at=self.ann.date_joined)
                Friendship.objects.create(from_user=self.person("Asker"), to_user=self.ann)
                EventRSVP.objects.create(event=event, user=other, status="going")
        event = make_event()
        paths = ["/my-plans/", "/my-plans/friends/", event.get_absolute_url()]

        def count(path):
            invalidate_active_theme_cache()
            with CaptureQueriesContext(connection) as captured:
                self.assertEqual(self.client.get(path).status_code, 200)
            return len(captured)
        add(2)
        for path in paths:
            self.client.get(path)
        before = {path: count(path) for path in paths}
        add(5)
        for path in paths:
            with self.subTest(path):
                self.assertLessEqual(count(path), before[path])
