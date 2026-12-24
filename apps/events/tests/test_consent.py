"""Performers confirm their own slots, and venues can take events off their page."""

from datetime import timedelta

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.core.models import Notification
from apps.events.forms import EventForm
from apps.events.models import Event, EventRSVP, EventSlot

from .helpers import (
    make_creator, make_event, make_event_slot, make_user, make_venue, make_venue_area,
)

CONFIRMED, PENDING = EventSlot.Status.CONFIRMED, EventSlot.Status.PENDING


def notes(user):
    return [n.message for n in Notification.objects.filter(recipient=user)]


class SlotConfirmationTest(TestCase):
    def setUp(self):
        self.organizer = make_user()
        self.event = make_event(created_by=self.organizer)
        self.performer = make_creator(display_name="River Band")

    def organizer_saves(self, creator, slot=None, **data):
        self.client.force_login(self.organizer)
        url = (reverse("events:edit_slot", args=[self.event.slug, slot.pk]) if slot
               else reverse("events:add_slot", args=[self.event.slug]))
        self.client.post(url, {"creator": creator.pk, "status": CONFIRMED, "sort_order": 0, **data})
        return self.event.slots.get()

    def answer(self, slot, answer, user=None):
        self.client.force_login(user or self.performer.user)
        return self.client.post(
            reverse("events:answer_slot", args=[self.event.slug, slot.pk]), {"answer": answer})

    def test_organizer_cannot_confirm_someone_else(self):
        self.assertEqual(self.organizer_saves(self.performer).status, PENDING)
        self.assertIn("Please confirm", notes(self.performer.user)[0])

    def test_organizer_cannot_confirm_when_editing(self):
        slot = make_event_slot(self.event, self.performer, status=PENDING)
        self.assertEqual(self.organizer_saves(self.performer, slot).status, PENDING)

    def test_editing_a_confirmed_slot_keeps_it_confirmed(self):
        slot = make_event_slot(self.event, self.performer)
        slot = self.organizer_saves(self.performer, slot, set_description="Acoustic")
        self.assertEqual((slot.status, slot.set_description), (CONFIRMED, "Acoustic"))

    def test_swapping_the_performer_asks_the_new_one(self):
        other = make_creator(display_name="Hill Band")
        slot = make_event_slot(self.event, self.performer)
        self.assertEqual(self.organizer_saves(other, slot).status, PENDING)
        self.assertIn("added to the lineup", notes(other.user)[0])
        self.assertIn("removed from the lineup", notes(self.performer.user)[0])

    def test_unclaimed_profile_stays_unconfirmed(self):
        self.assertEqual(
            self.organizer_saves(make_creator(user=None, display_name="Unclaimed")).status, PENDING)

    def test_organizer_can_confirm_their_own_act(self):
        self.performer.managers.add(self.organizer)
        self.assertEqual(self.organizer_saves(self.performer).status, CONFIRMED)

    def test_performer_or_manager_confirms(self):
        manager = make_user()
        self.performer.managers.add(manager)
        for user in (self.performer.user, manager):
            slot = make_event_slot(self.event, self.performer, status=PENDING)
            self.answer(slot, "confirm", user)
            slot.refresh_from_db()
            self.assertEqual(slot.status, CONFIRMED)
        self.assertIn("River Band confirmed", notes(self.organizer)[0])

    def test_performer_takes_themselves_off(self):
        for status in (PENDING, CONFIRMED):
            slot = make_event_slot(self.event, self.performer, status=status)
            self.answer(slot, "remove")
            self.assertFalse(self.event.slots.exists())
        self.assertIn("took themselves off", notes(self.organizer)[0])

    def test_nobody_else_can_answer(self):
        slot = make_event_slot(self.event, self.performer, status=PENDING)
        for user in (self.organizer, make_user()):
            for answer in ("confirm", "remove"):
                self.assertEqual(self.answer(slot, answer, user).status_code, 404)
        slot.refresh_from_db()
        self.assertEqual(slot.status, PENDING)

    def test_performer_sees_a_draft_until_they_leave_it(self):
        Event.objects.filter(pk=self.event.pk).update(is_published=False)
        slot = make_event_slot(self.event, self.performer, status=PENDING)
        url = self.event.get_absolute_url()
        self.client.force_login(make_user())
        self.assertEqual(self.client.get(url).status_code, 404)
        self.client.force_login(self.performer.user)
        self.assertContains(self.client.get(url), "Is that right?")
        self.assertContains(self.client.get(reverse("events:my_events")), "Are you playing?")
        self.assertRedirects(self.answer(slot, "remove"), reverse("events:my_events"))
        self.assertEqual(self.client.get(url).status_code, 404)

    def test_performer_cannot_see_an_event_hidden_by_suspension(self):
        Event.objects.filter(pk=self.event.pk).update(is_published=False, hidden_by_suspension=True)
        make_event_slot(self.event, self.performer, status=PENDING)
        self.client.force_login(self.performer.user)
        self.assertEqual(self.client.get(self.event.get_absolute_url()).status_code, 404)
        self.assertNotContains(self.client.get(reverse("events:my_events")), "Are you playing?")


class VenueRemovalTest(TestCase):
    def setUp(self):
        self.venue = make_venue(name="The Hall")
        self.organizer = make_user(date_joined=timezone.now() - timedelta(days=30))
        self.event = make_event(created_by=self.organizer, title="Not Ours", venue=self.venue)

    def remove(self, user):
        self.client.force_login(user)
        return self.client.post(reverse("events:remove_from_venue", args=[self.event.slug]))

    def test_venue_removes_event(self):
        fan = make_user()
        EventRSVP.objects.create(event=self.event, user=fan)
        make_event_slot(self.event, make_creator(), venue_area=make_venue_area(self.venue))
        self.client.force_login(self.venue.user)
        self.assertContains(self.client.get(self.event.get_absolute_url()), "Remove from venue")

        self.assertRedirects(self.remove(self.venue.user), self.venue.get_absolute_url())
        self.event.refresh_from_db()
        self.assertIsNone(self.event.venue)
        self.assertTrue(self.event.is_published)
        self.assertIsNone(self.event.slots.get().venue_area)
        self.client.logout()
        self.assertNotContains(self.client.get(self.venue.get_absolute_url()), "Not Ours")
        self.assertContains(self.client.get(self.event.get_absolute_url()), "To be confirmed")
        self.assertIn("removed", notes(self.organizer)[0])
        self.assertIn("no longer at The Hall", notes(fan)[0])

    def edit(self, **data):
        self.client.force_login(self.organizer)
        return self.client.post(reverse("events:edit", args=[self.event.slug]), {
            "title": "Not Ours", "event_type": "concert", "is_free": "on",
            "start_datetime": "2030-01-01T19:00", "is_published": "on", **data,
        })

    def test_event_cannot_go_back_but_can_go_elsewhere(self):
        fan = make_user()
        EventRSVP.objects.create(event=self.event, user=fan)
        self.remove(self.venue.user)
        self.assertContains(self.edit(venue=self.venue.pk), "removed this event from its page")
        self.edit(location_name="City Park")
        self.assertTrue(any("moved to City Park" in n for n in notes(fan)))

    def test_only_the_venue_can_remove(self):
        for user in (self.organizer, make_venue().user):
            self.assertEqual(self.remove(user).status_code, 403)
        self.event.refresh_from_db()
        self.assertEqual(self.event.venue, self.venue)

    def test_venue_is_told_once(self):
        Event.objects.filter(pk=self.event.pk).update(is_published=False)
        for ticked in ("on", "", "on"):
            self.edit(venue=self.venue.pk, is_published=ticked)
        self.assertEqual(sum("listed at The Hall" in n for n in notes(self.venue.user)), 1)

    def test_venue_is_not_told_about_its_own_event(self):
        self.venue.managers.add(self.organizer)
        Event.objects.filter(pk=self.event.pk).update(is_published=False)
        self.edit(venue=self.venue.pk)
        self.assertEqual(notes(self.venue.user), [])

    def test_block_stops_new_listings(self):
        self.venue.user.profile.blocked_users.add(self.organizer)
        data = {"title": "X", "event_type": "concert", "start_datetime": "2030-01-01T19:00",
                "venue": self.venue.pk, "is_free": "on"}
        self.assertIn("venue", EventForm(data, user=self.organizer).errors)
        # An event already there can still be edited.
        self.assertTrue(EventForm(data, instance=self.event, user=self.organizer).is_valid())
