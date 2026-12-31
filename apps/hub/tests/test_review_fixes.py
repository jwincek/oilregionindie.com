"""
Regression tests for problems found in a review of the whole hub, where one
member's action reached further than it should.
"""

from datetime import timedelta

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.commerce.forms import ProductForm
from apps.core.forms import ProfileAvailabilityForm
from apps.core.models import Address, BlockedWord, Notification
from apps.creators.forms import CreatorMembershipForm, CreatorProfileForm, MediaItemForm
from apps.events.forms import (
    BookingFeedbackForm, BookingRequestForm, BookingResponseForm, EndorsementForm,
    EventForm, EventSlotForm,
)
from apps.events.models import BookingFeedback, BookingRequest, Endorsement, Event, EventSlot
from apps.events.tests.helpers import (
    accept_bookings, make_booking_request, make_creator, make_event, make_user, make_venue,
)
from apps.venues.forms import VenueContactForm, VenueProfileForm

REQUEST = {"event_type": "concert", "preferred_dates": "Any Friday", "message": "Hello"}


def event_data(**changes):
    start = timezone.localtime() + timedelta(days=9)
    return {
        "title": "Show", "event_type": "concert", "is_free": "on", "is_published": "on",
        "start_datetime": start.strftime("%Y-%m-%dT%H:%M"), **changes,
    }


class ReviewTestCase(TestCase):
    def setUp(self):
        self.performer, self.owner, self.manager = make_user(), make_user(), make_user()
        self.creator = make_creator(user=self.performer, display_name="Cee")
        self.venue = make_venue(user=self.owner, name="Vee")
        self.venue.managers.add(self.manager)

    def booking(self, **kwargs):
        return make_booking_request(self.creator, self.venue, status="accepted", **kwargs)


class HiddenProfileTest(ReviewTestCase):
    def test_owners_cannot_bring_back_what_an_admin_hid(self):
        event = make_event(created_by=self.owner, venue=self.venue)
        EventSlot.objects.create(event=event, creator=self.creator, status="confirmed")
        for user, profile, url in (
            (self.performer, self.creator, reverse("creators:submit_for_review")),
            (self.owner, self.venue, reverse("venues:submit_for_review", args=[self.venue.slug])),
        ):
            profile.publish_status = "suppressed"
            profile.save()
            self.client.force_login(user)
            response = self.client.post(url, follow=True)
            profile.refresh_from_db()
            self.assertEqual(profile.publish_status, "suppressed")
            self.assertContains(response, "hidden by the hub team")
        self.client.logout()
        self.assertNotContains(self.client.get(event.get_absolute_url()), "Cee")


class BlockedWordsTest(ReviewTestCase):
    def test_every_text_field_is_checked(self):
        BlockedWord.objects.create(word="badword")
        for form_class in (
            EventForm, EventSlotForm, BookingRequestForm, BookingResponseForm,
            BookingFeedbackForm, EndorsementForm, ProfileAvailabilityForm, ProductForm,
            CreatorProfileForm, MediaItemForm, CreatorMembershipForm,
            VenueProfileForm, VenueContactForm,
        ):
            self.assertTrue(form_class.no_blocked_words)
            for field in form_class.no_blocked_words:
                with self.subTest(form=form_class.__name__, field=field):
                    form = form_class({field: "a b@dword here"})
                    self.assertIn("content that isn't allowed", " ".join(form.errors.get(field, [])))

    def test_an_event_is_refused_with_the_reason(self):
        BlockedWord.objects.create(word="badword")
        self.client.force_login(self.owner)
        response = self.client.post(reverse("events:create"), event_data(title="badword night"))
        self.assertContains(response, "content that isn&#x27;t allowed")
        self.assertFalse(Event.objects.exists())


class EventTest(ReviewTestCase):
    def test_a_negative_price_is_an_error_not_a_crash(self):
        self.client.force_login(self.owner)
        data = event_data(price_dollars="-5")
        del data["is_free"]
        response = self.client.post(reverse("events:create"), data)
        self.assertEqual(response.status_code, 200)
        self.assertIn("price_dollars", response.context["form"].errors)

    def test_the_location_filter_finds_events_away_from_venues(self):
        town = Address.objects.create(city="Franklin", state="PA")
        make_event(created_by=self.owner, title="Street Fair", location_name="Liberty St",
                   location_address=town)
        for place, found in (("franklin", True), ("Liberty", True), ("Titusville", False)):
            response = self.client.get(reverse("events:listing"), {"location": place})
            self.assertEqual("Street Fair" in response.content.decode(), found, place)


class BookingTest(ReviewTestCase):
    def test_requests_need_a_profile_that_accepts_them(self):
        for user, direction, profile in (
            (self.performer, "to-venue", self.venue), (self.owner, "to-creator", self.creator),
        ):
            self.client.force_login(user)
            url = reverse("events:booking_create", args=[direction, profile.slug])
            BookingRequest.objects.all().delete()
            self.assertRedirects(self.client.post(url, REQUEST), profile.get_absolute_url())
            self.assertFalse(BookingRequest.objects.exists())
            accept_bookings(profile)
            self.client.post(url, REQUEST)
            self.assertEqual(BookingRequest.objects.count(), 1)

    def test_a_performer_confirms_the_event_a_venue_makes(self):
        self.client.force_login(self.owner)
        self.client.post(
            reverse("events:create_from_booking", args=[self.booking().pk]),
            event_data(venue=self.venue.pk))
        slot = EventSlot.objects.get()
        self.assertEqual(slot.status, "pending")
        self.assertIn("Please confirm", Notification.objects.get(recipient=self.performer).message)
        self.assertTrue(slot.event.can_be_edited_by(self.manager))

    def test_a_performer_who_makes_the_event_is_confirmed(self):
        self.client.force_login(self.performer)
        self.client.post(
            reverse("events:create_from_booking", args=[self.booking().pk]),
            event_data(venue=self.venue.pk))
        slot = EventSlot.objects.get()
        self.assertEqual(slot.status, "confirmed")
        self.assertFalse(slot.event.can_be_edited_by(self.owner))

    def test_feedback_is_shown_to_the_other_party_only(self):
        booking = self.booking()
        BookingFeedback.objects.create(booking=booking, author=self.owner, body="from the owner")
        url = reverse("events:booking_detail", args=[booking.pk])
        for user, shown in ((self.manager, False), (self.performer, True)):
            self.client.force_login(user)
            self.assertEqual("from the owner" in self.client.get(url).content.decode(), shown)

    def test_deleting_an_account_erases_the_history_of_its_bookings(self):
        booking = self.booking(initiated_by=self.owner)
        booking.response_message = "call me on 555"
        booking.save()
        other = make_booking_request(make_creator(), self.venue, initiated_by=self.owner)
        self.client.force_login(self.performer)
        self.client.post(reverse("delete_account"), {"confirm": "DELETE"})
        self.assertFalse(BookingRequest.history.filter(id=booking.pk).exists())
        self.assertTrue(BookingRequest.history.filter(id=other.pk).exists())

    def test_a_profile_handed_over_keeps_its_history(self):
        booking = self.booking(initiated_by=self.performer)
        self.venue.user = self.manager
        self.venue.save()
        self.client.force_login(self.owner)
        self.client.post(reverse("delete_account"), {"confirm": "DELETE"})
        self.assertTrue(BookingRequest.history.filter(id=booking.pk).exists())


class EndorsementTest(ReviewTestCase):
    def test_nobody_endorses_themselves(self):
        own = make_venue(user=self.performer, name="Mine")
        self.client.force_login(self.performer)
        self.client.post(reverse("events:endorse", args=[self.creator.slug, own.slug]), {"body": "I am great"})
        self.assertFalse(Endorsement.objects.exists())
        self.client.post(reverse("events:endorse", args=[self.creator.slug, self.venue.slug]), {"body": "Great room"})
        self.assertEqual(Endorsement.objects.count(), 1)
