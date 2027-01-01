"""An owner deleting one of their pages and keeping the account."""

from django.core import mail
from django.test import TestCase
from django.urls import reverse

from apps.commerce.models import OrderItem
from apps.commerce.tests.helpers import make_order, make_order_item, make_product
from apps.core.models import Notification
from apps.creators.models import CreatorProfile
from apps.creators.tests.helpers import make_band
from apps.events.models import BookingRequest
from apps.events.tests.helpers import (
    make_booking_request, make_creator, make_event, make_event_slot, make_past_event, make_user, make_venue,
)
from apps.venues.models import VenueProfile


class PageDeletionTestCase(TestCase):
    def setUp(self):
        self.owner = make_user()
        self.solo = make_creator(user=self.owner, display_name="Dana Solo")
        self.band = make_band(user=self.owner, display_name="The Derricks")
        self.venue = make_venue(user=self.owner, name="Derrick Hall")
        self.client.force_login(self.owner)

    def url(self, page):
        kind = "venue" if isinstance(page, VenueProfile) else "creator"
        return reverse("delete_page", args=[kind, page.slug])

    def delete(self, page, word="DELETE"):
        return self.client.post(self.url(page), {"confirm": word}, follow=True)


class PageDeletionTest(PageDeletionTestCase):
    def test_only_that_page_goes(self):
        response = self.delete(self.band)
        self.assertContains(response, "The Derricks was deleted.")
        self.assertEqual(list(CreatorProfile.owned_by(self.owner)), [self.solo])
        self.assertTrue(VenueProfile.objects.filter(pk=self.venue.pk).exists())

    def test_the_word_is_needed(self):
        for word in ("", "delete", "no"):
            self.assertContains(self.delete(self.band, word), "Nothing was deleted")
        self.client.get(self.url(self.band))
        self.assertTrue(CreatorProfile.objects.filter(pk=self.band.pk).exists())

    def test_only_the_owner_can(self):
        manager = make_user()
        self.band.managers.add(manager)
        for user in (manager, make_user(is_staff=True)):
            self.client.force_login(user)
            self.assertEqual(self.client.get(self.url(self.band)).status_code, 403)
            self.assertEqual(self.delete(self.band).status_code, 403)
        self.client.logout()
        self.assertIn("login", self.delete(self.band).redirect_chain[0][0])
        self.assertTrue(CreatorProfile.objects.filter(pk=self.band.pk).exists())

    def test_edit_pages_link_to_it_for_the_owner_only(self):
        manager = make_user()
        for page, name in ((self.band, "creators:edit"), (self.venue, "venues:edit")):
            page.managers.add(manager)
            self.client.force_login(self.owner)
            self.assertContains(self.client.get(reverse(name, args=[page.slug])), self.url(page))
            self.client.force_login(manager)
            self.assertNotContains(self.client.get(reverse(name, args=[page.slug])), self.url(page))

    def test_managers_are_named_and_told(self):
        manager = make_user()
        self.band.managers.add(manager)
        self.assertContains(self.client.get(self.url(self.band)), manager.profile.get_display_name())
        self.delete(self.band)
        self.assertIn("was deleted by its owner", Notification.objects.get(recipient=manager).message)

    def test_history_is_erased_for_that_page_only(self):
        self.assertTrue(CreatorProfile.history.filter(id=self.band.pk).exists())
        self.delete(self.band)
        self.assertFalse(CreatorProfile.history.filter(id=self.band.pk).exists())
        self.assertTrue(CreatorProfile.history.filter(id=self.solo.pk).exists())

    def test_unshipped_orders_come_first(self):
        item = make_order_item(make_order(status="paid"), make_product(self.band))
        self.assertContains(self.delete(self.band), "orders that haven&#x27;t shipped")
        self.assertTrue(CreatorProfile.objects.filter(pk=self.band.pk).exists())
        # Another page's orders are not in the way.
        self.delete(self.venue)
        self.assertFalse(VenueProfile.objects.filter(pk=self.venue.pk).exists())
        OrderItem.objects.filter(pk=item.pk).update(is_fulfilled=True)
        self.assertContains(self.client.get(self.url(self.band)), "people who bought downloads")
        self.delete(self.band)
        self.assertIsNone(OrderItem.objects.get(pk=item.pk).creator)


class WhatOthersSeeTest(PageDeletionTestCase):
    """The effect on people who had something to do with the page."""

    def test_events_at_a_deleted_venue_keep_its_name(self):
        event = make_event(created_by=make_user(), venue=self.venue)
        self.delete(self.venue)
        event.refresh_from_db()
        self.assertEqual(event.location_display, "Derrick Hall")
        self.assertEqual(self.client.get(event.get_absolute_url()).status_code, 200)

    def test_events_stay_without_the_performer(self):
        event = make_event(created_by=self.owner, organizing_creator=self.band)
        make_event_slot(event, self.band)
        self.delete(self.band)
        event.refresh_from_db()
        self.assertIsNone(event.organizing_creator)
        self.assertFalse(event.slots.exists())

    def test_the_other_side_of_a_booking_is_told_once(self):
        host, helper = make_user(), make_user()
        hall = make_venue(user=host, name="Other Hall")
        hall.managers.add(helper)
        for status in ("pending", "accepted"):
            make_booking_request(self.band, hall, initiated_by=self.owner, status=status)
        with self.captureOnCommitCallbacks(execute=True):
            self.delete(self.band)
        self.assertFalse(BookingRequest.objects.exists())
        for person in (host, helper):
            self.assertIn("If you agreed on a date", Notification.objects.get(recipient=person).message)
        self.assertEqual([m.to for m in mail.outbox], [[host.email]])

    def test_finished_bookings_are_not_mentioned(self):
        host = make_user()
        hall = make_venue(user=host, name="Other Hall")
        make_booking_request(self.band, hall, initiated_by=self.owner, status="declined")
        make_booking_request(
            self.band, hall, initiated_by=self.owner, status="accepted", resulting_event=make_past_event())
        self.delete(self.band)
        self.assertFalse(Notification.objects.filter(recipient=host).exists())

    def test_long_names_fit_in_the_notice(self):
        host = make_user()
        hall = make_venue(user=host, name="H" * 250)
        CreatorProfile.objects.filter(pk=self.band.pk).update(display_name="B" * 250)
        make_booking_request(self.band, hall, initiated_by=self.owner, status="accepted")
        self.delete(self.band)
        self.assertLessEqual(len(Notification.objects.get(recipient=host).message), 500)

    def test_deleting_an_account_tells_them_too(self):
        host = make_user()
        make_booking_request(
            self.band, make_venue(user=host), initiated_by=self.owner, status="pending")
        # Both sides are the leaver's own here, so nobody is left to tell.
        make_booking_request(self.band, self.venue, initiated_by=self.owner, status="pending")
        self.client.post(reverse("delete_account"), {"confirm": "DELETE"})
        self.assertFalse(CreatorProfile.objects.filter(pk=self.band.pk).exists())
        self.assertEqual(Notification.objects.get().recipient, host)
