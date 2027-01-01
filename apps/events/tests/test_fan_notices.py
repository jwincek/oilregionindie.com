"""Followers hear about new events once, and people are reminded the day before."""

from datetime import datetime, timedelta

from django.core import mail
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.core.models import Notification
from apps.core.suspension import set_suspended
from apps.creators.tests.helpers import make_creator, make_user
from apps.events.fan_notices import DAILY_NEW_EVENT_NOTICES, send_reminders, tell_followers
from apps.events.models import BookingRequest, Event, EventRSVP
from apps.events.publishing import approve
from apps.venues.tests.helpers import make_venue

from .helpers import make_booking_request, make_event, make_event_slot, make_past_event


class TellFollowersTest(TestCase):
    def setUp(self):
        self.fan = make_user()
        self.band = make_creator(display_name="The Example Band")
        self.fan.profile.followed_creators.add(self.band)

    def told(self, user=None):
        return list(Notification.objects.filter(
            recipient=user or self.fan, notification_type="new_event").values_list("message", flat=True))

    def band_event(self, **kwargs):
        return make_event(created_by=self.band.user, organizing_creator=self.band, **kwargs)

    def test_told_once_even_if_it_is_unpublished_and_published_again(self):
        event = self.band_event(title="Big Show")
        self.assertEqual(tell_followers(), 1)
        self.assertIn('The Example Band has a new event: "Big Show"', self.told()[0])
        for is_published in (False, True):
            event.is_published = is_published
            event.save()
            self.assertEqual(tell_followers(), 0)
        self.assertEqual(len(self.told()), 1)
        self.assertEqual(mail.outbox, [])

    def test_told_when_it_becomes_public(self):
        event = self.band_event(is_published=False, awaiting_review=True)
        self.assertEqual(tell_followers(), 0)
        approve(event)
        self.assertEqual(tell_followers(), 1)

    def test_a_performer_who_confirms_later(self):
        event = make_event(title="Fair")
        slot = make_event_slot(event, self.band, status="pending")
        self.assertEqual(tell_followers(), 0)
        slot.status = "confirmed"
        slot.save()
        self.assertEqual(tell_followers(), 1)
        self.assertEqual(tell_followers(), 0)

    def test_several_events_make_one_notice(self):
        for title in ("One", "Two", "Three"):
            self.band_event(title=title)
        self.assertEqual(tell_followers(), 1)
        self.assertIn("3 new events", self.told()[0])
        self.assertIn("and 1 more", self.told()[0])

    def test_daily_limit(self):
        for _ in range(DAILY_NEW_EVENT_NOTICES + 2):
            self.band_event()
            tell_followers()
        self.assertEqual(len(self.told()), DAILY_NEW_EVENT_NOTICES)

    def test_events_nobody_should_hear_about(self):
        self.band_event(is_published=False)
        self.band_event(status=Event.Status.CANCELLED)
        make_past_event(created_by=self.band.user, organizing_creator=self.band)
        hidden = make_creator(publish_status="draft")
        self.fan.profile.followed_creators.add(hidden)
        make_event(created_by=hidden.user, organizing_creator=hidden)
        self.assertEqual(tell_followers(), 0)

    def test_people_who_should_not_be_told(self):
        def follower():
            user = make_user()
            user.profile.followed_creators.add(self.band)
            return user

        off, suspended, blocker, blocked, going = (follower() for _ in range(5))
        off.profile.new_event_notices = False
        off.profile.save()
        set_suspended(suspended.profile, True)
        blocker.profile.blocked_users.add(self.band.user)
        self.band.user.profile.blocked_users.add(blocked)
        EventRSVP.objects.create(event=self.band_event(), user=going)
        tell_followers()
        self.assertEqual(
            set(Notification.objects.filter(notification_type="new_event").values_list("recipient", flat=True)),
            {self.fan.pk})

    def test_listing_an_event_at_a_venue_does_not_reach_its_followers_unless_it_agreed(self):
        venue = make_venue(name="Example Hall")
        regular = make_user()
        regular.profile.followed_venues.add(venue)
        make_event(title="Uninvited", venue=venue)
        self.assertEqual(tell_followers(), 0)
        booked = make_event(created_by=self.band.user, title="Booked", venue=venue)
        make_booking_request(self.band, venue, status=BookingRequest.Status.ACCEPTED, resulting_event=booked)
        make_event(created_by=venue.user, title="Its own", venue=venue)
        tell_followers()
        self.assertIn("2 new events", self.told(regular)[0])
        self.assertNotIn("Uninvited", self.told(regular)[0])


class ReminderTest(TestCase):
    def setUp(self):
        self.fan = make_user()
        self.now = self.at(12, 10)

    def at(self, day, hour):
        # The clocks go forward on 14 March 2027.
        return timezone.make_aware(datetime(2027, 3, day, hour))

    def plan(self, title="Show", day=13, hour=20, user=None, status="going", answered=None, **kwargs):
        event = make_event(title=title, start_datetime=self.at(day, hour), **kwargs)
        rsvp = EventRSVP.objects.create(event=event, user=user or self.fan, status=status)
        EventRSVP.objects.filter(pk=rsvp.pk).update(created_at=answered or self.at(1, 9))
        return event

    def test_one_email_and_one_notification(self):
        first = self.plan("Matinee", hour=14, location_name="Town Park")
        self.plan("Late Show", hour=23, status="interested")
        self.plan("Today", day=12)
        self.plan("In two days", day=14, hour=0)
        self.assertEqual(send_reminders(self.now), 1)
        Notification.objects.update(created_at=self.now)
        self.assertEqual(send_reminders(self.now + timedelta(hours=1)), 0)
        [message] = mail.outbox
        self.assertEqual(message.to, [self.fan.email])
        self.assertIn("2 events", message.subject)
        for text in ("Saturday, March 13, 2:00 PM", "Town Park", "You said: Going", "You said: Interested",
                     first.get_absolute_url(), "http", reverse("preferences")):
            self.assertIn(text, message.body)
        self.assertNotIn("Today", message.body)
        self.assertNotIn("In two days", message.body)
        notice = Notification.objects.get(notification_type="reminder")
        self.assertEqual(notice.url, reverse("my_plans"))

    def test_across_the_clock_change(self):
        self.plan(day=14, hour=23)
        self.plan("Monday", day=15, hour=0)
        self.assertEqual(send_reminders(self.at(13, 10)), 1)
        self.assertEqual(len(mail.outbox), 1)
        self.assertNotIn("Monday", mail.outbox[0].body)

    def test_not_at_night(self):
        self.plan()
        for hour in (0, 9, 21):
            self.assertEqual(send_reminders(self.at(12, hour)), 0)
        self.assertEqual(send_reminders(self.at(12, 20)), 1)

    def test_nobody_is_reminded_needlessly(self):
        self.plan(answered=self.at(12, 8))
        event = self.plan()
        Event.objects.filter(pk=event.pk).update(status=Event.Status.CANCELLED)
        self.plan(is_published=False)
        off, suspended = make_user(), make_user()
        off.profile.event_reminders = False
        off.profile.save()
        set_suspended(suspended.profile, True)
        self.plan(user=off)
        self.plan(user=suspended)
        own = self.plan()
        Event.objects.filter(pk=own.pk).update(created_by=self.fan)
        self.assertEqual(send_reminders(self.now), 0)
        self.assertEqual(mail.outbox, [])

    def test_both_can_be_turned_off_in_preferences(self):
        self.client.force_login(self.fan)
        r = self.client.get(reverse("preferences"))
        self.assertContains(r, 'name="event_reminders"')
        self.assertContains(r, 'name="new_event_notices"')
        self.client.post(reverse("preferences"), {"event_reminders": "1"})
        self.fan.profile.refresh_from_db()
        self.assertTrue(self.fan.profile.event_reminders)
        self.assertFalse(self.fan.profile.new_event_notices)
