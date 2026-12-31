"""One person can't flood another's notifications by doing and undoing things."""

from datetime import timedelta

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.community.models import CommunityPost
from apps.core.models import Notification
from apps.creators.tests.helpers import make_creator, make_user
from apps.events.models import BookingRequest, Endorsement, Event, EventRSVP, EventSlot
from apps.events.notifications import DAILY_NOTICES
from apps.events.tests.helpers import accept_bookings, make_booking_request, make_event
from apps.venues.tests.helpers import make_venue

EVENT = {
    "title": "Show", "event_type": "concert", "start_datetime": "2099-05-01T20:00",
    "status": "scheduled", "is_free": "on", "is_published": "on", "location_name": "The park",
}


class NoticeTestCase(TestCase):
    def setUp(self):
        self.target, self.actor = make_user(), make_user()
        self.actor.date_joined = timezone.now() - timedelta(days=60)
        self.actor.save()
        self.performer = make_creator(user=self.target, display_name="Performer")
        self.client.force_login(self.actor)

    def notices(self):
        return Notification.objects.filter(recipient=self.target).count()


class RepeatedNoticeTest(NoticeTestCase):
    def test_following_again_and_again(self):
        for _ in range(6):
            self.client.post(reverse("follow_creator", args=[self.performer.slug]))
        self.assertEqual(self.notices(), 1)

    def test_liking_again_and_again(self):
        post = CommunityPost.objects.create(author=self.target, title="Hi", body="Hello")
        for _ in range(6):
            self.client.post(reverse("community:toggle_like", args=[post.pk]))
        self.assertEqual(self.notices(), 1)

    def test_endorsing_again_and_again(self):
        venue = make_venue(user=self.actor)
        for _ in range(3):
            self.client.post(
                reverse("events:endorse", args=[self.performer.slug, venue.slug]), {"body": "Great to work with"})
            endorsement = Endorsement.objects.get()
            self.client.post(reverse("events:delete_endorsement", args=[endorsement.pk]))
        self.assertEqual(self.notices(), 1)

    def test_adding_to_a_lineup_again_and_again(self):
        event = make_event(created_by=self.actor)
        for _ in range(DAILY_NOTICES):
            self.client.post(
                reverse("events:add_slot", args=[event.slug]),
                {"creator": self.performer.pk, "status": "pending", "sort_order": 0})
            self.client.post(reverse("events:delete_slot", args=[event.slug, EventSlot.objects.get().pk]))
        self.assertEqual(self.notices(), DAILY_NOTICES)

    def test_moving_an_event_again_and_again(self):
        event = make_event(created_by=self.actor, title="Show")
        EventRSVP.objects.create(event=event, user=self.target, status="going")
        for i in range(DAILY_NOTICES + 3):
            self.client.post(
                reverse("events:edit", args=[event.slug]), {**EVENT, "location_name": f"Place {i}"})
        self.assertEqual(self.notices(), DAILY_NOTICES)
        # Tomorrow they hear about it again.
        Notification.objects.update(created_at=timezone.now() - timedelta(days=2))
        last_place = {"location_name": f"Place {DAILY_NOTICES + 2}"}
        self.client.post(
            reverse("events:edit", args=[event.slug]), {**EVENT, **last_place, "status": "cancelled"})
        self.assertEqual(self.notices(), DAILY_NOTICES + 1)


class BookingLimitTest(NoticeTestCase):
    def test_no_event_from_a_booking_after_a_block(self):
        booking = make_booking_request(self.performer, make_venue(user=self.actor))
        booking.status = "accepted"
        booking.save()
        self.target.profile.blocked_users.add(self.actor)
        self.client.post(reverse("events:create_from_booking", args=[booking.pk]), EVENT)
        self.assertFalse(Event.objects.exists())

    def test_hidden_profiles_cannot_send_booking_requests(self):
        message = {
            "event_type": "concert", "preferred_dates": "Any Friday",
            "message": "We would love to play at your venue some time this spring.",
        }
        profile = make_creator(user=self.actor, publish_status="suppressed")
        to_venue = reverse("events:booking_create", args=["to-venue", accept_bookings(make_venue(user=self.target)).slug])
        accept_bookings(self.performer)
        self.client.post(to_venue, message)
        own_venue = make_venue(user=self.actor, publish_status="suppressed")
        self.client.post(reverse("events:booking_create", args=["to-creator", self.performer.slug]), message)
        self.assertFalse(BookingRequest.objects.exists())

        for hidden in (profile, own_venue):
            hidden.publish_status = "published"
            hidden.save()
        self.client.post(to_venue, message)
        self.assertEqual(BookingRequest.objects.count(), 1)


class EditEndorsementTest(NoticeTestCase):
    def test_the_edit_link_opens_the_form(self):
        endorsement = Endorsement.objects.create(
            creator=self.performer, venue=make_venue(user=self.actor), author=self.actor, body="Good")
        url = reverse("events:edit_endorsement", args=[endorsement.pk])
        self.assertContains(self.client.get(url), "Good")
        self.client.post(url, {"body": "Excellent to work with"})
        endorsement.refresh_from_db()
        self.assertEqual(endorsement.body, "Excellent to work with")
