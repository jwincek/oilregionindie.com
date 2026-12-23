"""Duplicating an event (issue #21), and organizers' access to drafts."""

from datetime import datetime, timedelta
from unittest.mock import patch

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.core.models import Address, Notification
from apps.events.duplication import suggested_times
from apps.events.models import Event, EventSlot, EventView

from .helpers import (
    make_creator, make_event, make_event_slot, make_user, make_venue,
    make_venue_area,
)


def local(*args):
    return timezone.make_aware(datetime(*args))


class SuggestedTimesTest(TestCase):
    def suggest(self, now, start, end=None):
        with patch("apps.events.duplication.timezone.now", return_value=now), \
             patch("django.utils.timezone.now", return_value=now):
            return suggested_times(Event(start_datetime=start, end_datetime=end))

    def test_upcoming_event_moves_one_week(self):
        start, end = self.suggest(
            local(2026, 6, 1, 12), local(2026, 6, 5, 19), local(2026, 6, 5, 22))
        self.assertEqual(start, local(2026, 6, 12, 19))
        self.assertEqual(end, local(2026, 6, 12, 22))

    def test_old_event_moves_to_next_matching_weekday(self):
        start, end = self.suggest(local(2026, 6, 1, 12), local(2026, 3, 6, 19))
        self.assertEqual(start, local(2026, 6, 5, 19))
        self.assertIsNone(end)

    def test_local_time_survives_a_clock_change(self):
        start, _ = self.suggest(local(2026, 10, 28, 12), local(2026, 10, 30, 19))
        self.assertEqual(timezone.localtime(start).strftime("%m-%d %H:%M"), "11-06 19:00")


class DuplicateEventTest(TestCase):
    def setUp(self):
        self.user = make_user()
        self.client.force_login(self.user)
        self.venue = make_venue(user=self.user)
        self.source = make_event(
            created_by=self.user, title="Open Mic", venue=self.venue,
            event_type="open_mic", description="Bring a song.",
            is_free=False, ticket_price_cents=500,
            poster_image="events/posters/mic.jpg",
            status=Event.Status.POSTPONED,
        )

    def url(self, event=None):
        return reverse("events:duplicate", args=[(event or self.source).slug])

    def submit(self, event=None, **changes):
        """Post back what the form shows, as a browser would."""
        form = self.client.get(self.url(event)).context["form"]
        data = {}
        for name in form.fields:
            value = form[name].value()
            if name in ("poster_image", "status") or value in (None, False):
                continue
            if isinstance(value, datetime):
                value = value.strftime("%Y-%m-%dT%H:%M")
            data[name] = getattr(value, "pk", value)
        data.update(changes)
        response = self.client.post(self.url(event), data)
        self.assertEqual(response.status_code, 302, getattr(response, "context", None) and response.context["form"].errors)
        return Event.objects.exclude(pk=(event or self.source).pk).get()

    def test_opening_the_form_saves_nothing(self):
        response = self.client.get(self.url())
        self.assertContains(response, "Duplicate Event")
        self.assertEqual(Event.objects.count(), 1)

    def test_copies_details_but_not_status(self):
        copy = self.submit()
        self.assertEqual(copy.title, "Open Mic")
        self.assertEqual(copy.venue, self.venue)
        self.assertEqual(copy.description, "Bring a song.")
        self.assertEqual(copy.ticket_price_cents, 500)
        self.assertEqual(copy.poster_image.name, "events/posters/mic.jpg")
        self.assertEqual(copy.status, Event.Status.SCHEDULED)
        self.assertEqual(copy.created_by, self.user)
        self.assertEqual(copy.organizing_venue, self.venue)
        self.assertNotEqual(copy.slug, self.source.slug)
        self.assertGreater(copy.start_datetime, self.source.start_datetime)
        self.source.refresh_from_db()
        self.assertEqual(self.source.status, Event.Status.POSTPONED)

    def test_unchanged_address_keeps_its_map_pin_in_a_separate_record(self):
        address = Address.objects.create(
            street="1 Seneca St", city="Oil City", state="PA",
            latitude="41.430000", longitude="-79.700000")
        source = make_event(created_by=self.user, title="Market",
                            location_name="Town square", location_address=address)
        self.source.delete()
        copy = self.submit(source)
        self.assertNotEqual(copy.location_address_id, address.pk)
        self.assertEqual(str(copy.location_address.latitude), "41.430000")

    def test_changed_address_does_not_keep_the_old_pin(self):
        address = Address.objects.create(
            street="1 Seneca St", city="Oil City", state="PA",
            latitude="41.430000", longitude="-79.700000")
        source = make_event(created_by=self.user, title="Market",
                            location_name="Town square", location_address=address)
        self.source.delete()
        copy = self.submit(source, location_city="Franklin")
        self.assertIsNone(copy.location_address.latitude)

    def test_other_organizers_profiles_are_not_claimed(self):
        other = make_creator()
        self.source.organizing_creator = other
        self.source.save()
        copy = self.submit()
        self.assertIsNone(copy.organizing_creator)

    def test_only_organizers_can_duplicate(self):
        self.client.force_login(make_user())
        self.assertEqual(self.client.get(self.url()).status_code, 403)
        self.client.logout()
        self.assertEqual(self.client.get(self.url()).status_code, 302)

    def test_lineup_is_left_out_by_default(self):
        make_event_slot(self.source, make_creator())
        self.assertEqual(self.submit().slots.count(), 0)

    def test_copied_lineup_is_unconfirmed_and_notified(self):
        area = make_venue_area(self.venue)
        performer = make_creator()
        make_event_slot(self.source, performer, venue_area=area)
        make_event_slot(self.source, None, guest_name="Guest", sort_order=1)
        make_event_slot(self.source, make_creator(), status=EventSlot.Status.CANCELLED)
        make_event_slot(self.source, make_creator(publish_status="draft"))
        blocked = make_creator()
        self.user.profile.blocked_users.add(blocked.user)
        make_event_slot(self.source, blocked)

        slots = list(self.submit(copy_lineup="on").lineup)
        self.assertEqual([s.creator for s in slots], [performer, None])
        self.assertEqual({s.status for s in slots}, {EventSlot.Status.PENDING})
        self.assertEqual(slots[0].venue_area, area)
        self.assertEqual(
            list(Notification.objects.values_list("recipient", flat=True)),
            [performer.user_id])

    def test_unclaimed_performer_is_copied(self):
        performer = make_creator()
        type(performer).objects.filter(pk=performer.pk).update(user=None)
        make_event_slot(self.source, performer)
        self.assertEqual(self.submit(copy_lineup="on").slots.count(), 1)

    def test_rate_limit_keeps_the_form(self):
        with patch("apps.events.views.too_many_recent", return_value=True):
            response = self.client.post(self.url(), {
                "title": "Typed title", "event_type": "open_mic",
                "start_datetime": "2030-01-01T19:00"})
        self.assertContains(response, "a lot of events recently")
        self.assertContains(response, "Typed title")
        self.assertEqual(Event.objects.count(), 1)


class OrganizerAccessTest(TestCase):
    def setUp(self):
        self.user = make_user()
        self.draft = make_event(created_by=self.user, is_published=False)

    def test_organizer_sees_draft_with_edit_and_duplicate_links(self):
        self.client.force_login(self.user)
        response = self.client.get(self.draft.get_absolute_url())
        self.assertContains(response, "Draft.")
        self.assertContains(response, reverse("events:edit", args=[self.draft.slug]))
        self.assertContains(response, reverse("events:duplicate", args=[self.draft.slug]))
        self.assertEqual(EventView.objects.count(), 0)

    def test_draft_is_hidden_from_everyone_else(self):
        url = self.draft.get_absolute_url()
        self.assertEqual(self.client.get(url).status_code, 404)
        self.client.force_login(make_user())
        self.assertEqual(self.client.get(url).status_code, 404)

    def test_visitors_see_no_organizer_links(self):
        event = make_event(title="Public")
        self.assertNotContains(
            self.client.get(event.get_absolute_url()),
            reverse("events:duplicate", args=[event.slug]))
