"""What someone who manages a band's page, but doesn't own it, can and can't do."""

from django.core import mail
from django.test import TestCase
from django.urls import reverse

from apps.core.models import ProfileView
from apps.creators.models import CreatorProfile, MediaItem
from apps.core.models import Notification
from apps.events.notifications import notify_booking_status_changed
from apps.events.models import BookingRequest
from apps.events.tests.helpers import (
    accept_bookings, make_booking_request, make_creator, make_user, make_venue,
)

REQUEST = {"event_type": "concert", "preferred_dates": "Any Friday", "message": "Hello there"}


class BandManagerTestCase(TestCase):
    def setUp(self):
        self.owner = make_user()
        self.manager = make_user()
        self.stranger = make_user()
        self.band = make_creator(user=self.owner, display_name="The Band", profile_type="band")
        self.band.managers.add(self.manager)
        self.solo = make_creator(user=self.manager, display_name="Solo Act")
        self.venue = make_venue(name="The Hall")
        accept_bookings(self.venue)
        self.client.force_login(self.manager)

    def url(self, name, *args):
        return reverse(f"creators:{name}", args=[self.band.slug, *args])


class EditingTest(BandManagerTestCase):
    def test_every_editing_page_is_open_to_managers_only(self):
        item = MediaItem.objects.create(creator=self.band, title="Song", media_type="embed")
        link = self.band.social_links.create(platform="website", url="https://example.com")
        pages = [
            self.url("edit"), self.url("stats"), self.url("media_items"), self.url("add_media"),
            self.url("preview_embed"), self.url("edit_media", item.pk), self.url("social_links"),
            self.url("add_social_link"), self.url("edit_social_link", link.pk),
        ]
        posts = [
            self.url("submit_for_review"), self.url("bulk_upload_media"),
            self.url("delete_media", item.pk), self.url("delete_social_link", link.pk),
        ]
        for user, allowed in ((self.stranger, False), (self.owner, True), (self.manager, True)):
            self.client.force_login(user)
            for page in pages:
                with self.subTest(page=page, allowed=allowed):
                    self.assertEqual(self.client.get(page).status_code, 200 if allowed else 404)
            if not allowed:
                for page in posts:
                    self.assertEqual(self.client.post(page).status_code, 404)
        self.assertTrue(MediaItem.objects.filter(pk=item.pk).exists())
        self.client.post(self.url("delete_media", item.pk))
        self.assertFalse(MediaItem.objects.filter(pk=item.pk).exists())

    def test_changes_reach_the_band_and_not_the_managers_own_profile(self):
        self.client.post(self.url("add_social_link"), {"platform": "facebook", "url": "https://facebook.com/theband", "sort_order": 0})
        self.assertEqual(self.band.social_links.count(), 1)
        self.assertEqual(self.solo.social_links.count(), 0)

    def test_an_item_of_another_page_cannot_be_reached_through_the_band(self):
        other = make_creator()
        item = MediaItem.objects.create(creator=other, title="Theirs", media_type="embed")
        self.assertEqual(self.client.post(self.url("delete_media", item.pk)).status_code, 404)
        self.assertTrue(MediaItem.objects.filter(pk=item.pk).exists())

    def test_the_address_without_a_name_is_still_your_own_profile(self):
        page = self.client.get(reverse("creators:edit"))
        self.assertEqual(page.context["profile"], self.solo)

    def test_the_forms_on_the_page_point_at_the_band(self):
        page = self.client.get(self.url("edit"))
        self.assertContains(page, self.url("media_items"))
        self.assertContains(self.client.get(self.url("media_items")), self.url("add_media"))
        self.assertContains(self.client.get(self.url("add_media"), headers={"HX-Request": "true"}), self.url("add_media"))

    def test_the_payment_account_stays_with_the_owner(self):
        setup = reverse("commerce:connect_setup")
        self.assertNotContains(self.client.get(self.url("edit")), setup)
        self.client.force_login(self.owner)
        self.assertContains(self.client.get(self.url("edit")), setup)

    def test_the_menu_and_the_page_link_to_editing(self):
        page = self.client.get(self.band.get_absolute_url())
        self.assertContains(page, "Edit The Band")
        self.assertContains(page, "Edit profile")
        self.assertFalse(ProfileView.objects.filter(creator=self.band).exists())
        self.client.force_login(self.stranger)
        self.assertNotContains(self.client.get(self.band.get_absolute_url()), self.url("edit"))

    def test_run_by_lists_a_page_once(self):
        self.band.managers.add(self.stranger, self.owner)
        self.assertEqual(list(CreatorProfile.run_by(self.owner)), [self.band])


class BookingTest(BandManagerTestCase):
    def send(self, **data):
        return self.client.post(
            reverse("events:booking_create", args=["to-venue", self.venue.slug]), {**REQUEST, **data})

    def test_the_band_requests_are_in_the_managers_inbox_and_count(self):
        booking = make_booking_request(
            self.band, self.venue, initiated_by=self.venue.user,
            direction=BookingRequest.Direction.VENUE_TO_CREATOR)
        page = self.client.get(reverse("events:booking_inbox"))
        self.assertEqual(page.context["received_pending"], [booking])
        self.assertEqual(page.context["pending_booking_count"], 1)
        self.client.force_login(self.stranger)
        page = self.client.get(reverse("events:booking_inbox"))
        self.assertEqual(page.context["total_count"], 0)

    def test_a_manager_chooses_who_the_request_is_from(self):
        page = self.client.get(reverse("events:booking_create", args=["to-venue", self.venue.slug]))
        self.assertContains(page, 'name="from_creator"')
        self.assertEqual(page.context["creator"], self.solo)
        self.send(from_creator=self.band.slug)
        booking = BookingRequest.objects.get()
        self.assertEqual((booking.creator, booking.initiated_by), (self.band, self.manager))
        self.assertContains(self.client.get(reverse("events:booking_inbox")), "Request from The Band to The Hall")

    def test_a_manager_without_a_profile_can_send_for_the_band(self):
        self.solo.delete()
        self.client.force_login(type(self.manager).objects.get(pk=self.manager.pk))
        self.send()
        self.assertEqual(BookingRequest.objects.get().creator, self.band)

    def test_nobody_sends_for_a_page_they_do_not_run(self):
        self.client.force_login(self.stranger)
        self.send(from_creator=self.band.slug)
        self.assertFalse(BookingRequest.objects.exists())

    def test_the_form_wins_over_the_link_it_was_opened_from(self):
        address = reverse("events:booking_create", args=["to-venue", self.venue.slug])
        self.client.post(f"{address}?from_creator={self.solo.slug}", {**REQUEST, "from_creator": self.band.slug})
        self.assertEqual(BookingRequest.objects.get().creator, self.band)

    def test_a_manager_cannot_get_around_a_block_on_the_owner(self):
        self.venue.user.profile.blocked_users.add(self.owner)
        self.send(from_creator=self.band.slug)
        self.assertFalse(BookingRequest.objects.exists())
        self.send(from_creator=self.solo.slug)
        self.assertTrue(BookingRequest.objects.exists())

    def test_a_hidden_band_is_not_offered(self):
        CreatorProfile.objects.filter(pk=self.band.pk).update(publish_status="suppressed")
        self.send(from_creator=self.band.slug)
        self.assertEqual(BookingRequest.objects.get().creator, self.solo)


class ManagerNoticeTest(TestCase):
    """A new request reaches everyone who runs the page, each on their own."""

    def setUp(self):
        self.band = make_creator(user=make_user(), display_name="The Band")
        self.venue = make_venue()
        self.manager = make_user()
        self.band.managers.add(self.manager)

    def ask(self, **kwargs):
        booking = make_booking_request(self.band, self.venue, **kwargs)
        mail.outbox.clear()
        notify_booking_status_changed(booking)
        return [message.to for message in mail.outbox], set(
            Notification.objects.values_list("recipient", flat=True))

    def invite(self):
        return self.ask(initiated_by=self.venue.user,
                        direction=BookingRequest.Direction.VENUE_TO_CREATOR)

    def test_a_band_manager_is_told_in_a_separate_email(self):
        emails, told = self.invite()
        self.assertEqual(len(emails), 2)
        self.assertIn([self.manager.email], emails)
        self.assertEqual(told, {self.band.user.pk, self.manager.pk})

    def test_a_venue_manager_is_told(self):
        helper = make_user()
        self.venue.managers.add(helper)
        emails, told = self.ask(initiated_by=self.band.user)
        self.assertIn([helper.email], emails)
        self.assertEqual(told, {self.venue.user.pk, helper.pk})

    def test_not_if_they_sent_it_blocked_the_sender_or_are_inactive(self):
        self.venue.managers.add(self.manager)
        _, told = self.ask(initiated_by=self.manager)
        self.assertEqual(told, {self.venue.user.pk})
        Notification.objects.all().delete()

        self.manager.profile.blocked_users.add(self.venue.user)
        gone = make_user(is_active=False)
        self.band.managers.add(gone)
        emails, told = self.invite()
        self.assertEqual(len(emails), 1)
        self.assertEqual(told, {self.band.user.pk})

    def test_the_answer_goes_only_to_whoever_asked(self):
        emails, told = self.ask(initiated_by=self.venue.user, status="accepted",
                                direction=BookingRequest.Direction.VENUE_TO_CREATOR)
        self.assertEqual(emails, [[self.venue.user.email]])
        self.assertEqual(told, {self.venue.user.pk})
