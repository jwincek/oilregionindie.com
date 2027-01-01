"""Deleting events, products and groups, and correcting an event's organizer."""

from datetime import timedelta

from django.core.cache import cache
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.commerce.models import Order, OrderItem, Product, ProductGroup
from apps.commerce.tests.helpers import make_group, make_group_item, make_order, make_order_item, make_product
from apps.core.models import Notification
from apps.creators.tests.helpers import make_band
from apps.events.models import BookingRequest, Event, EventRSVP
from apps.events.tests.helpers import (
    make_booking_request, make_creator, make_event, make_event_slot, make_past_event, make_user, make_venue,
)


def messages_to(user):
    return list(Notification.objects.filter(recipient=user).values_list("message", flat=True))


class EventDeletionTest(TestCase):
    def setUp(self):
        cache.clear()
        self.owner = make_user()
        self.event = make_event(created_by=self.owner, title="Test Show")
        self.client.force_login(self.owner)

    def url(self, event=None):
        return reverse("events:delete", args=[(event or self.event).slug])

    def test_asks_first(self):
        response = self.client.get(self.url())
        self.assertContains(response, "cancel it instead")
        self.assertTrue(Event.objects.filter(pk=self.event.pk).exists())
        self.assertRedirects(self.client.post(self.url()), reverse("events:my_events"))
        self.assertFalse(Event.objects.filter(pk=self.event.pk).exists())

    def test_who_can(self):
        manager, band_owner = make_user(), make_user()
        band = make_band(user=band_owner)
        band.managers.add(manager)
        event = make_event(created_by=self.owner, organizing_creator=band)
        edit = reverse("events:edit", args=[event.slug])
        for user, allowed in ((manager, False), (band_owner, True), (self.owner, True)):
            self.client.force_login(user)
            self.assertEqual(self.client.get(self.url(event)).status_code, 200 if allowed else 403)
            check = self.assertContains if allowed else self.assertNotContains
            check(self.client.get(edit), self.url(event))
        for user in (manager, make_user(), make_user(is_staff=True)):
            self.client.force_login(user)
            self.assertEqual(self.client.post(self.url(event)).status_code, 403)
        self.client.logout()
        self.assertIn("login", self.client.post(self.url(event)).url)
        self.assertTrue(Event.objects.filter(pk=event.pk).exists())

    def people(self, event):
        fan, performer = make_user(), make_user()
        EventRSVP.objects.create(event=event, user=fan)
        make_event_slot(event, make_creator(user=performer))
        return fan, performer

    def test_people_who_planned_to_come_are_told_once(self):
        host = make_user()
        event = make_event(created_by=self.owner, title="Big Show", venue=make_venue(user=host))
        fan, performer = self.people(event)
        make_event_slot(event, make_creator(user=fan))
        follower = make_user()
        event.organizing_creator = make_creator(user=self.owner)
        event.save()
        follower.profile.followed_creators.add(event.organizing_creator)
        self.assertContains(self.client.get(self.url(event)), "the 1 person who said")
        self.client.post(self.url(event))
        for user in (fan, performer, host):
            [message] = messages_to(user)
            self.assertIn('"Big Show"', message)
            self.assertIn("may not be happening", message)
        self.assertEqual(messages_to(follower) + messages_to(self.owner), [])

    def test_nobody_is_told_about_past_or_cancelled_events(self):
        for event in (make_past_event(created_by=self.owner),
                      make_event(created_by=self.owner, status="cancelled")):
            fan, performer = self.people(event)
            self.client.post(self.url(event))
            self.assertEqual(messages_to(fan) + messages_to(performer), [])

    def test_whoever_added_it_is_told(self):
        band = make_band(user=self.owner)
        manager = make_user()
        event = make_past_event(created_by=manager, organizing_creator=band)
        self.client.post(self.url(event))
        self.assertEqual(len(messages_to(manager)), 1)

    def test_performers_cannot_be_flooded(self):
        performer = make_creator(user=make_user())
        for n in range(8):
            event = make_event(created_by=self.owner, title=f"Show {n}")
            make_event_slot(event, performer)
            self.client.post(self.url(event))
        self.assertEqual(len(messages_to(performer.user)), 6)

    def test_old_notices_do_not_lead_to_a_later_event(self):
        fan = make_user()
        note = Notification.objects.create(
            recipient=fan, notification_type="event", message="x", url=self.event.get_absolute_url())
        self.client.post(self.url())
        note.refresh_from_db()
        self.assertEqual(note.url, "")

    def test_a_booking_can_have_another_event(self):
        booking = make_booking_request(
            make_creator(user=make_user()), make_venue(user=self.owner),
            status=BookingRequest.Status.ACCEPTED, resulting_event=self.event)
        self.client.post(self.url())
        booking.refresh_from_db()
        self.assertIsNone(booking.resulting_event)


class AccountDeletionTellsPeopleTest(TestCase):
    def setUp(self):
        self.owner = make_user()
        self.client.force_login(self.owner)

    def delete_account(self, **choices):
        response = self.client.post(reverse("delete_account"), {"confirm": "DELETE", **choices})
        self.assertEqual(response.status_code, 200)

    def test_one_notice_for_everything_someone_planned(self):
        fan, other_fan = make_user(), make_user()
        for n in range(4):
            event = make_event(created_by=self.owner, title=f"Show {n}", start_datetime=timezone.now() + timedelta(days=n + 1))
            EventRSVP.objects.create(event=event, user=fan)
        EventRSVP.objects.create(event=event, user=other_fan)
        EventRSVP.objects.create(event=event, user=self.owner)
        self.delete_account()
        [message] = messages_to(fan)
        self.assertIn('"Show 0"', message)
        self.assertIn("and 2 more were removed", message)
        self.assertIn("they may not be happening", message)
        [message] = messages_to(other_fan)
        self.assertIn('"Show 3"', message)
        self.assertIn(" was removed", message)

    def test_long_titles_fit(self):
        fan = make_user()
        for n in range(3):
            EventRSVP.objects.create(event=make_event(created_by=self.owner, title="x" * 255), user=fan)
        self.delete_account()
        self.assertEqual(len(messages_to(fan)), 1)

    def test_past_and_cancelled_events_go_quietly(self):
        fan = make_user()
        for event in (make_past_event(created_by=self.owner), make_event(created_by=self.owner, status="cancelled")):
            EventRSVP.objects.create(event=event, user=fan)
        self.delete_account()
        self.assertEqual(messages_to(fan), [])

    def test_the_owner_of_the_page_is_told(self):
        band_owner = make_user()
        band = make_band(user=band_owner)
        band.managers.add(self.owner)
        make_event(created_by=self.owner, organizing_creator=band)
        self.delete_account()
        self.assertEqual(len(messages_to(band_owner)), 1)

    def test_events_that_stay_with_a_page_are_not_announced(self):
        band = make_band(user=self.owner)
        manager, fan = make_user(), make_user()
        band.managers.add(manager)
        event = make_event(created_by=self.owner, organizing_creator=band)
        EventRSVP.objects.create(event=event, user=fan)
        self.delete_account(**{f"page-creator-{band.pk}": manager.pk})
        self.assertTrue(Event.objects.filter(pk=event.pk).exists())
        self.assertEqual(messages_to(fan), [])


class OrganizerCorrectionTest(TestCase):
    def setUp(self):
        self.owner = make_user()
        self.solo = make_creator(user=self.owner, display_name="Dana Solo")
        self.band = make_band(user=self.owner, display_name="The Derricks")
        self.event = make_event(created_by=self.owner, organizing_creator=self.solo)

    def edit(self, user, event=None, **changes):
        event = event or self.event
        self.client.force_login(user)
        data = {"title": event.title, "event_type": "concert", "is_free": "on", "is_published": "on",
                "venue": event.venue_id or "",
                "start_datetime": timezone.localtime(event.start_datetime).strftime("%Y-%m-%dT%H:%M")}
        response = self.client.post(reverse("events:edit", args=[event.slug]), data | changes)
        event.refresh_from_db()
        return response

    def form(self, user):
        self.client.force_login(user)
        return self.client.get(reverse("events:edit", args=[self.event.slug])).context["form"]

    def test_it_can_be_corrected(self):
        form = self.form(self.owner)
        self.assertEqual(form["organizer"].initial, self.solo)
        self.assertEqual(list(form.fields)[:3], ["title", "event_type", "organizer"])
        self.edit(self.owner, organizer=self.band.pk)
        self.assertEqual(self.event.organizing_creator, self.band)
        self.edit(self.owner, organizer="")
        self.assertIsNone(self.event.organizing_creator)

    def test_someone_elses_page_cannot_be_chosen(self):
        other = make_creator(user=make_user())
        self.assertContains(self.edit(self.owner, organizer=other.pk), "Select a valid choice")
        self.assertEqual(self.event.organizing_creator, self.solo)

    def test_one_profile_is_no_choice_and_is_kept(self):
        user = make_user()
        event = make_event(created_by=user, organizing_creator=make_creator(user=user))
        self.edit(user, event)
        self.assertIsNotNone(event.organizing_creator)

    def test_a_manager_cannot_take_the_event(self):
        manager = make_user()
        make_creator(user=manager)
        self.solo.managers.add(manager)
        self.assertNotIn("organizer", self.form(manager).fields)
        self.edit(manager, organizer=manager.owned_creator_profiles.get().pk)
        self.assertEqual(self.event.organizing_creator, self.solo)

    def test_the_pages_owner_has_to_keep_one_of_theirs(self):
        event = make_event(created_by=make_user(), organizing_creator=self.solo)
        self.assertContains(self.edit(self.owner, event, organizer=""), "This field is required")
        self.edit(self.owner, event, organizer=self.band.pk)
        self.assertEqual(event.organizing_creator, self.band)

    def test_the_organizing_venue_follows_a_correction(self):
        mine, also_mine = make_venue(user=self.owner), make_venue(user=self.owner)
        event = make_event(created_by=self.owner, venue=mine, organizing_venue=mine)
        self.edit(self.owner, event, venue=also_mine.pk)
        self.assertEqual(event.organizing_venue, also_mine)
        self.edit(self.owner, event, venue=make_venue(user=make_user()).pk)
        self.assertEqual(event.organizing_venue, also_mine)


class ProductDeletionTest(TestCase):
    def setUp(self):
        self.creator = make_creator(user=make_user())
        self.product = make_product(creator=self.creator, title="Mug")
        self.client.force_login(self.creator.user)

    def delete(self, kind, item):
        return self.client.post(reverse(f"commerce:delete_{kind}", args=[item.pk]), follow=True)

    def test_a_group_goes_and_its_products_stay(self):
        group = make_group(creator=self.creator)
        make_group_item(group, self.product)
        self.assertContains(
            self.client.get(reverse("commerce:edit_group", args=[group.pk])),
            reverse("commerce:delete_group", args=[group.pk]))
        self.assertContains(
            self.client.get(reverse("commerce:delete_group", args=[group.pk])), "stay in your shop")
        self.assertContains(self.delete("group", group), "was deleted")
        self.assertFalse(ProductGroup.objects.exists())
        self.assertTrue(Product.objects.exists())

    def test_a_product_goes_and_its_sales_stay(self):
        make_order_item(make_order(status=Order.Status.FULFILLED), self.product, is_fulfilled=True)
        page = reverse("commerce:delete_product", args=[self.product.pk])
        self.assertContains(self.client.get(reverse("commerce:edit_product", args=[self.product.pk])), page)
        self.assertContains(self.client.get(page), "Past sales stay")
        self.assertTrue(Product.objects.exists())
        self.assertContains(self.delete("product", self.product), "was deleted")
        self.assertFalse(Product.objects.exists())
        self.assertEqual(OrderItem.objects.get().title, "Mug")

    def test_only_the_owner_can(self):
        group = make_group(creator=self.creator)
        manager = make_user()
        self.creator.managers.add(manager)
        for user in (manager, make_user()):
            self.client.force_login(user)
            self.assertEqual(self.delete("product", self.product).status_code, 404)
            self.assertEqual(self.delete("group", group).status_code, 404)
        self.assertTrue(Product.objects.exists() and ProductGroup.objects.exists())

    def assertKept(self, product, why):
        self.assertContains(self.delete("product", product), why)
        self.assertTrue(Product.objects.filter(pk=product.pk).exists())

    def test_it_stays_while_a_buyer_needs_it(self):
        item = make_order_item(make_order(status=Order.Status.PAID), self.product)
        self.assertKept(self.product, "haven&#x27;t shipped")
        Order.objects.filter(pk=item.order_id).update(status=Order.Status.PENDING)
        self.assertKept(self.product, "may be paying")
        Order.objects.filter(pk=item.order_id).update(created_at=timezone.now() - timedelta(days=2))
        self.assertContains(self.delete("product", self.product), "was deleted")

    def test_a_download_that_sold_stays(self):
        song = make_product(creator=self.creator, title="Song", is_digital=True)
        item = make_order_item(make_order(status=Order.Status.FULFILLED), song, is_fulfilled=True)
        self.assertKept(song, "can still get it")
        OrderItem.objects.filter(pk=item.pk).update(is_fulfilled=False)
        Order.objects.filter(pk=item.order_id).update(status=Order.Status.REFUNDED)
        self.assertContains(self.delete("product", song), "was deleted")
