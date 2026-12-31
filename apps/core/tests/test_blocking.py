"""
User-to-user blocking (issue #89): the helper, the toggle views, and
enforcement at the follow / booking / notification boundaries.
"""
from django.test import TestCase
from django.urls import reverse

from apps.community.models import CommunityPost
from apps.core.blocks import is_blocked_between
from apps.core.models import Notification
from apps.creators.tests.helpers import make_creator, make_user
from apps.events.models import BookingRequest, Endorsement, EventSlot
from apps.events.tests.helpers import accept_bookings, make_event, make_event_slot
from apps.venues.tests.helpers import make_venue


class IsBlockedBetweenTest(TestCase):
    def test_block_is_bidirectional_in_effect(self):
        a, b = make_user(), make_user()
        a.profile.blocked_users.add(b)
        self.assertTrue(is_blocked_between(a, b))
        self.assertTrue(is_blocked_between(b, a))  # one-sided intent, two-sided effect

    def test_no_block_is_false(self):
        self.assertFalse(is_blocked_between(make_user(), make_user()))

    def test_same_user_is_false(self):
        u = make_user()
        u.profile.blocked_users.add(u)  # nonsensical but must not report a self-block
        self.assertFalse(is_blocked_between(u, u))


class BlockToggleViewTest(TestCase):
    def setUp(self):
        self.owner = make_user()
        self.creator = make_creator(user=self.owner)
        self.blocker = make_user()
        self.client.force_login(self.blocker)
        self.url = reverse("block_creator", kwargs={"slug": self.creator.slug})

    def test_block_then_unblock(self):
        self.client.post(self.url)
        self.assertTrue(self.blocker.profile.blocked_users.filter(pk=self.owner.pk).exists())
        self.client.post(self.url)
        self.assertFalse(self.blocker.profile.blocked_users.filter(pk=self.owner.pk).exists())

    def test_cannot_block_yourself(self):
        self.client.force_login(self.owner)
        r = self.client.post(self.url)
        self.assertEqual(r.status_code, 404)

    def test_htmx_returns_partial(self):
        r = self.client.post(self.url, HTTP_HX_REQUEST="true")
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "unblock")

    def test_blocking_severs_existing_follow(self):
        self.blocker.profile.followed_creators.add(self.creator)
        self.client.post(self.url)
        self.assertFalse(
            self.blocker.profile.followed_creators.filter(pk=self.creator.pk).exists()
        )


class FollowBlockedTest(TestCase):
    def test_cannot_follow_across_a_block(self):
        owner = make_user()
        creator = make_creator(user=owner)
        fan = make_user()
        owner.profile.blocked_users.add(fan)
        self.client.force_login(fan)
        self.client.post(reverse("follow_creator", kwargs={"slug": creator.slug}))
        self.assertFalse(fan.profile.followed_creators.filter(pk=creator.pk).exists())


class BookingBlockedTest(TestCase):
    def test_blocked_sender_cannot_book(self):
        owner = make_user()
        venue = make_venue(user=owner)
        sender = make_user()
        accept_bookings(venue)
        make_creator(user=sender)  # sender needs a creator profile to book a venue
        owner.profile.blocked_users.add(sender)
        self.client.force_login(sender)
        r = self.client.post(
            reverse("events:booking_create",
                    kwargs={"direction": "to-venue", "profile_slug": venue.slug}),
            {"event_type": "concert", "preferred_dates": "August", "message": "hi"},
        )
        self.assertEqual(r.status_code, 302)
        self.assertFalse(
            BookingRequest.objects.filter(initiated_by=sender).exists()
        )


class ReplyNotificationBlockedTest(TestCase):
    def test_blocked_reply_creates_no_notification(self):
        author = make_user()
        post = CommunityPost.objects.create(author=author, body="original")
        replier = make_user()
        author.profile.blocked_users.add(replier)
        self.client.force_login(replier)
        self.client.post(
            reverse("community:reply", kwargs={"pk": post.pk}),
            {"body": "a reply"},
        )
        # The reply itself is allowed (public content); the notification is not.
        self.assertTrue(CommunityPost.objects.filter(parent=post, author=replier).exists())
        self.assertFalse(
            Notification.objects.filter(
                recipient=author, notification_type=Notification.NotificationType.REPLY
            ).exists()
        )


class LineupBlockedTest(TestCase):
    def setUp(self):
        self.organizer = make_user()
        self.event = make_event(created_by=self.organizer)
        self.creator = make_creator()
        self.client.force_login(self.organizer)

    def add(self):
        return self.client.post(reverse("events:add_slot", args=[self.event.slug]), {
            "creator": self.creator.pk, "sort_order": 0, "status": "confirmed"})

    def test_can_add_without_a_block(self):
        self.add()
        self.assertTrue(EventSlot.objects.exists())

    def test_cannot_add_a_performer_across_a_block(self):
        self.creator.user.profile.blocked_users.add(self.organizer)
        response = self.add()
        self.assertContains(response, "You can&#x27;t add this performer")
        self.assertFalse(EventSlot.objects.exists())

    def test_a_co_organizer_cannot_add_them_either(self):
        self.creator.user.profile.blocked_users.add(self.organizer)
        self.event.organizing_venue = make_venue()
        self.event.save()
        self.client.force_login(self.event.organizing_venue.user)
        self.add()
        self.assertFalse(EventSlot.objects.exists())

    def test_an_existing_slot_can_still_be_edited(self):
        slot = make_event_slot(self.event, self.creator)
        self.creator.user.profile.blocked_users.add(self.organizer)
        self.client.post(reverse("events:edit_slot", args=[self.event.slug, slot.pk]), {
            "creator": self.creator.pk, "sort_order": 0, "status": "cancelled"})
        slot.refresh_from_db()
        self.assertEqual(slot.status, "cancelled")


class EndorsementBlockedTest(TestCase):
    def setUp(self):
        self.creator, self.venue = make_creator(), make_venue()
        self.client.force_login(self.creator.user)
        self.url = reverse("events:endorse", args=[self.creator.slug, self.venue.slug])

    def test_cannot_endorse_across_a_block(self):
        self.venue.user.profile.blocked_users.add(self.creator.user)
        self.client.post(self.url, {"body": "Great room"})
        self.assertFalse(Endorsement.objects.exists())

    def test_blocking_hides_an_earlier_endorsement_from_both_pages(self):
        self.client.post(self.url, {"body": "Great room"})
        pages = self.venue.get_absolute_url(), self.creator.get_absolute_url()
        for page in pages:
            self.assertContains(self.client.get(page), "Great room")
        # Either side's block has the same effect.
        for blocker, blocked in ((self.venue.user, self.creator.user),
                                 (self.creator.user, self.venue.user)):
            blocker.profile.blocked_users.add(blocked)
            for page in pages:
                self.assertNotContains(self.client.get(page), "Great room")
            blocker.profile.blocked_users.clear()
        self.assertContains(self.client.get(pages[0]), "Great room")

    def test_unclaimed_profiles_keep_their_endorsements(self):
        Endorsement.objects.create(
            creator=self.creator, venue=self.venue, author=self.creator.user, body="Great room")
        type(self.venue).objects.filter(pk=self.venue.pk).update(user=None)
        self.assertContains(self.client.get(self.venue.get_absolute_url()), "Great room")
