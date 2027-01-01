"""Deleting an account that owns a page other people help run."""

from django.contrib.auth import get_user_model
from django.core import mail
from django.test import TestCase
from django.urls import reverse

from apps.commerce.models import OrderItem
from apps.commerce.tests.helpers import make_order, make_order_item, make_product
from apps.core.models import Notification
from apps.creators.models import CreatorProfile
from apps.events.models import BookingRequest, Event
from apps.events.tests.helpers import (
    make_booking_request, make_creator, make_event, make_user, make_venue,
)
from apps.venues.models import VenueProfile

User = get_user_model()


class SharedPageDeletionTest(TestCase):
    def setUp(self):
        self.owner = make_user()
        self.manager = make_user()
        self.venue = make_venue(user=self.owner, name="Shared Hall")
        self.venue.managers.add(self.manager)
        self.client.force_login(self.owner)

    def delete(self, **choices):
        answers = {f"page-{key}-{page.pk}": answer for key, (page, answer) in choices.items()}
        return self.client.post(reverse("delete_account"), {"confirm": "DELETE", **answers})

    def owner_exists(self):
        return User.objects.filter(pk=self.owner.pk).exists()

    def test_nothing_is_deleted_without_a_choice(self):
        response = self.client.post(reverse("delete_account"), {"confirm": "DELETE"}, follow=True)
        self.assertContains(response, "Choose what happens to each page")
        self.assertTrue(self.owner_exists())
        self.assertTrue(VenueProfile.objects.filter(pk=self.venue.pk).exists())

    def test_a_stranger_or_suspended_manager_cannot_be_chosen(self):
        self.delete(venue=(self.venue, make_user().pk))
        self.assertTrue(self.owner_exists())
        self.manager.profile.is_suspended = True
        self.manager.profile.save()
        other = make_user()
        self.venue.managers.add(other)
        self.delete(venue=(self.venue, self.manager.pk))
        self.assertTrue(self.owner_exists())

    def test_handing_over_keeps_the_page_events_and_bookings(self):
        event = make_event(created_by=self.owner, venue=self.venue)
        elsewhere = make_event(created_by=self.owner, title="Elsewhere")
        sent = make_booking_request(
            make_creator(), self.venue, initiated_by=self.owner,
            direction=BookingRequest.Direction.VENUE_TO_CREATOR)
        response = self.delete(venue=(self.venue, self.manager.pk))
        self.assertContains(response, "Shared Hall now belongs to")

        self.assertFalse(self.owner_exists())
        self.venue.refresh_from_db()
        self.assertEqual(self.venue.user, self.manager)
        self.assertFalse(self.venue.managers.exists())
        event.refresh_from_db()
        self.assertEqual(event.created_by, self.manager)
        sent.refresh_from_db()
        self.assertEqual(sent.initiated_by, self.manager)
        self.assertFalse(Event.objects.filter(pk=elsewhere.pk).exists())
        self.assertEqual(self.client.get(self.venue.get_absolute_url()).status_code, 200)

        self.assertIn("You now own", Notification.objects.get(recipient=self.manager).message)
        self.assertEqual(mail.outbox[-1].to, [self.manager.email])
        self.assertFalse(VenueProfile.history.filter(user_id=self.owner.pk).exists())

    def test_choosing_delete_deletes_the_page(self):
        self.delete(venue=(self.venue, "delete"))
        self.assertFalse(self.owner_exists())
        self.assertFalse(VenueProfile.objects.filter(pk=self.venue.pk).exists())
        self.assertFalse(Notification.objects.filter(recipient=self.manager).exists())

    def test_a_page_hidden_by_suspension_stays_hidden(self):
        VenueProfile.objects.filter(pk=self.venue.pk).update(
            publish_status="suppressed", hidden_by_suspension=True)
        self.delete(venue=(self.venue, self.manager.pk))
        self.venue.refresh_from_db()
        self.assertEqual(self.venue.publish_status, "suppressed")
        self.assertFalse(self.venue.hidden_by_suspension)


class SharedBandDeletionTest(SharedPageDeletionTest):
    """The same rules for a creator page, plus the limits that only it has."""

    def setUp(self):
        super().setUp()
        self.band = make_creator(
            user=self.owner, display_name="Shared Band",
            stripe_account_id="acct_old", stripe_onboarded=True)
        self.band.managers.add(self.manager)

    def delete(self, **choices):
        choices.setdefault("creator", (self.band, "delete"))
        return super().delete(**choices)

    def test_payment_account_and_past_sales_do_not_move(self):
        product = make_product(self.band)
        order = make_order()
        item = make_order_item(order, product, is_fulfilled=True)
        self.delete(venue=(self.venue, "delete"), creator=(self.band, self.manager.pk))
        self.band.refresh_from_db()
        self.assertEqual(self.band.user, self.manager)
        self.assertEqual(self.band.stripe_account_id, "")
        self.assertFalse(self.band.can_accept_payments)
        self.assertTrue(self.band.products.exists())
        self.assertIsNone(OrderItem.objects.get(pk=item.pk).creator)

    def test_a_manager_with_a_creator_profile_cannot_take_over_a_second(self):
        make_creator(user=self.manager)
        self.delete(venue=(self.venue, "delete"), creator=(self.band, self.manager.pk))
        self.assertTrue(self.owner_exists())
        page = self.client.get(reverse("preferences"))
        self.assertContains(page, "contact us before you delete your account")
        self.delete(venue=(self.venue, "delete"))
        self.assertFalse(CreatorProfile.objects.filter(pk=self.band.pk).exists())


class DeletionFormTest(TestCase):
    def test_it_lists_shared_pages_and_the_ones_that_will_go(self):
        owner, manager = make_user(), make_user()
        shared = make_venue(user=owner, name="Shared Hall")
        shared.managers.add(manager)
        make_venue(user=owner, name="Solo Room")
        self.client.force_login(owner)
        page = self.client.get(reverse("preferences"))
        self.assertContains(page, f'name="page-venue-{shared.pk}"')
        self.assertContains(page, f"Hand it over to {manager.username}")
        self.assertContains(page, "<strong>Solo Room</strong>")
