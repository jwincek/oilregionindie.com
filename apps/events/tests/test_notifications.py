"""
Tests for apps.events.notifications.notify_booking_status_changed — email
and in-app notice to the other party of a booking request, on create /
accept / decline (silent on withdrawn / expired).

Event and lineup notifications are covered in test_rsvp.py and
test_relocation_lineup_notify.py.
"""

from django.core import mail
from django.test import TestCase, override_settings

from apps.core.models import Notification
from apps.creators.tests.helpers import make_creator, make_user
from apps.events.models import BookingRequest
from apps.events.notifications import notify_booking_status_changed
from apps.events.tests.helpers import make_booking_request
from apps.venues.tests.helpers import make_venue


@override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend")
class NotifyBookingStatusChangedTest(TestCase):
    def setUp(self):
        mail.outbox.clear()
        self.creator_user = make_user()
        self.venue_user = make_user()
        self.creator = make_creator(user=self.creator_user,
                                    display_name="Headliner")
        self.venue = make_venue(user=self.venue_user, name="Main Stage")

    # ----- pending: brand-new request fan-out -----

    def test_pending_creator_initiated_emails_venue_and_notifies_venue_user(self):
        booking = make_booking_request(
            creator=self.creator, venue=self.venue,
            direction=BookingRequest.Direction.CREATOR_TO_VENUE,
        )
        notify_booking_status_changed(booking)
        # Email lands on the venue's booking email (falls back to user.email).
        self.assertEqual(mail.outbox[0].to, [self.venue.booking_email])
        self.assertIn("Booking request from Headliner",
                      mail.outbox[0].subject)
        # In-app notification routed to the venue owner.
        notif = Notification.objects.get(recipient=self.venue_user)
        self.assertEqual(notif.notification_type,
                         Notification.NotificationType.BOOKING)
        self.assertEqual(notif.actor, booking.initiated_by)
        self.assertIn("Main Stage", notif.message)

    def test_pending_venue_initiated_emails_creator_and_notifies_creator_user(self):
        booking = make_booking_request(
            creator=self.creator, venue=self.venue,
            direction=BookingRequest.Direction.VENUE_TO_CREATOR,
        )
        notify_booking_status_changed(booking)
        self.assertEqual(mail.outbox[0].to,
                         [self.creator.booking_email or self.creator_user.email])
        self.assertIn("Booking invitation from Main Stage",
                      mail.outbox[0].subject)
        notif = Notification.objects.get(recipient=self.creator_user)
        self.assertEqual(notif.notification_type,
                         Notification.NotificationType.BOOKING)

    # ----- accepted / declined: response fan-out -----

    def test_accepted_creator_initiated_emails_creator_initiator(self):
        booking = make_booking_request(
            creator=self.creator, venue=self.venue,
            direction=BookingRequest.Direction.CREATOR_TO_VENUE,
            status=BookingRequest.Status.ACCEPTED,
            response_message="See you Friday",
        )
        notify_booking_status_changed(booking)
        # Email goes to the initiator (the creator user, who originated
        # the request).
        self.assertEqual(mail.outbox[0].to, [booking.initiated_by.email])
        self.assertIn("accepted", mail.outbox[0].subject)
        self.assertIn("See you Friday", mail.outbox[0].body)
        # Notification recipient is the initiator (no actor on responses).
        notif = Notification.objects.get(recipient=booking.initiated_by)
        self.assertIsNone(notif.actor)
        self.assertIn("accepted", notif.message)

    def test_declined_venue_initiated_emails_initiator(self):
        booking = make_booking_request(
            creator=self.creator, venue=self.venue,
            direction=BookingRequest.Direction.VENUE_TO_CREATOR,
            status=BookingRequest.Status.DECLINED,
        )
        notify_booking_status_changed(booking)
        self.assertEqual(mail.outbox[0].to, [booking.initiated_by.email])
        self.assertIn("declined", mail.outbox[0].subject)
        # No response_message → body shouldn't include the "Response:" header.
        self.assertNotIn("Response:", mail.outbox[0].body)
        notif = Notification.objects.get(recipient=booking.initiated_by)
        self.assertIn("declined", notif.message)

    # ----- terminal states: silent -----

    def test_withdrawn_status_is_silent(self):
        booking = make_booking_request(
            creator=self.creator, venue=self.venue,
            status=BookingRequest.Status.WITHDRAWN,
        )
        notify_booking_status_changed(booking)
        self.assertEqual(len(mail.outbox), 0)
        self.assertEqual(Notification.objects.count(), 0)

    def test_expired_status_is_silent(self):
        booking = make_booking_request(
            creator=self.creator, venue=self.venue,
            status=BookingRequest.Status.EXPIRED,
        )
        notify_booking_status_changed(booking)
        self.assertEqual(len(mail.outbox), 0)
        self.assertEqual(Notification.objects.count(), 0)
