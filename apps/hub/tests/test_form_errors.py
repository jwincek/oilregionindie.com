"""
When a form isn't saved, the page has to say why.

Every form page is opened, then sent back with an error forced on every field.
Add new forms to form_pages().
"""

import html
from unittest import mock

from django import forms
from django.test import TestCase
from django.urls import reverse

from apps.commerce.tests.helpers import make_group, make_product
from apps.community.models import CommunityPost
from apps.community.tests.test_opportunities import make_opportunity
from apps.core.models import AvailabilityType, ProfileAvailability
from apps.creators.models import CreatorSocialLink, MediaItem
from apps.events.forms import EventForm, EventSlotForm
from apps.events.models import EventSlot
from apps.events.tests.helpers import (
    accept_bookings,
    make_booking_request, make_creator, make_event, make_user, make_venue,
)
from apps.venues.models import FeaturedItem, VenueContact, VenueSocialLink

full_clean = forms.BaseForm.full_clean


def fail_every_field(form):
    full_clean(form)
    if form.is_bound:
        for name in form.fields:
            form._errors[name] = form.error_class([f"problem with {name}!"])
        form._errors["__all__"] = form.error_class(["problem with everything!"])


class EveryFormShowsItsErrorsTest(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.user = make_user()
        cls.newcomer = make_user()
        cls.creator = make_creator(user=cls.user)
        cls.venue = make_venue(user=cls.user)
        cls.kind = AvailabilityType.objects.get_or_create(
            slug="accepting-booking-requests", defaults={"name": "Accepting bookings"},
        )[0]

    def form_pages(self):
        creator, venue = self.creator, self.venue
        other = make_venue(user=make_user())
        ProfileAvailability.objects.create(venue=other, availability_type=self.kind)
        available = ProfileAvailability.objects.create(venue=venue, availability_type=self.kind)
        event = make_event(created_by=self.user, venue=venue)
        slot = EventSlot.objects.create(event=event, creator=creator)
        accept_bookings(other)
        booking = make_booking_request(creator=creator, venue=other, status="accepted")
        media = MediaItem.objects.create(creator=creator, title="Song", media_type="image")
        link = CreatorSocialLink.objects.create(creator=creator, platform="website", url="https://a.org")
        venue_link = VenueSocialLink.objects.create(venue=venue, platform="website", url="https://a.org")
        contact = VenueContact.objects.create(venue=venue, method="email", value="a@example.com")
        post = CommunityPost.objects.create(author=self.user, title="Hi", body="Hello")
        product, group = make_product(creator=creator), make_group(creator=creator)
        featured = FeaturedItem.objects.create(venue=venue, name="Mug", image="mug.png")
        pages = [
            ("creators:edit",), ("creators:add_media",), ("creators:edit_media", media.pk),
            ("creators:add_social_link",), ("creators:edit_social_link", link.pk),
            ("venues:setup",), ("venues:edit", venue.slug),
            ("venues:whats_on_now", venue.slug),
            ("venues:add_featured_item", venue.slug),
            ("venues:edit_featured_item", venue.slug, featured.pk),
            ("venues:add_social_link", venue.slug),
            ("venues:edit_social_link", venue.slug, venue_link.pk),
            ("venues:add_contact", venue.slug), ("venues:edit_contact", venue.slug, contact.pk),
            ("events:create",), ("events:edit", event.slug), ("events:duplicate", event.slug),
            ("events:add_slot", event.slug), ("events:edit_slot", event.slug, slot.pk),
            ("events:create_from_booking", booking.pk),
            ("events:booking_create", "to-venue", other.slug),
            ("events:endorse", creator.slug, other.slug),
            ("community:create",), ("community:edit", post.pk),
            ("opportunities:create",),
            ("opportunities:edit", make_opportunity(posted_by=self.user).pk),
            ("add_availability", "venue", venue.slug),
            ("edit_availability", "venue", venue.slug, available.pk),
            ("commerce:create_product",), ("commerce:edit_product", product.pk),
            ("commerce:create_group",), ("commerce:edit_group", group.pk),
            ("commerce:add_product_image", product.pk),
            ("request_takedown",), ("preferences",),
            ("invite_manager", "venue", venue.slug), ("invite_manager", "creator", creator.slug),
        ]
        return [(self.user, *page) for page in pages] + [(self.newcomer, "creators:setup")]

    def test_every_error_is_shown(self):
        for user, name, *args in self.form_pages():
            with self.subTest(page=name):
                self.client.force_login(user)
                url = reverse(name, args=args)
                page = self.client.get(url)
                self.assertEqual(page.status_code, 200)
                with mock.patch.object(forms.BaseForm, "full_clean", fail_every_field):
                    response = self.client.post(url, {"any": "thing"})
                self.assertEqual(response.status_code, 200)
                shown = html.unescape(response.content.decode())
                missing = [
                    field for field in [*page.context["form"].fields, "everything"]
                    if f"problem with {field}!" not in shown
                ]
                self.assertEqual(missing, [])

    def test_an_inline_form_with_errors_replaces_only_itself(self):
        """Its own target is the list, which would leave nothing to send to again."""
        self.client.force_login(self.user)
        url = reverse("venues:add_contact", args=[self.venue.slug])
        response = self.client.post(url, {"value": ""})
        self.assertEqual(response["HX-Retarget"], "closest [data-inline-form]")
        self.assertContains(response, "data-inline-form")
        self.assertNotIn("HX-Retarget", self.client.get(url))

    def test_views_that_redirect_say_what_was_wrong(self):
        self.client.force_login(self.user)
        booking = make_booking_request(
            creator=self.creator, venue=make_venue(user=make_user()), status="accepted",
        )
        post = CommunityPost.objects.create(author=self.user, title="Hi", body="Hello")
        for url, message in (
            (reverse("community:reply", args=[post.pk]), "Your reply wasn't posted."),
            (reverse("events:booking_feedback", args=[booking.pk]), "Your feedback wasn't saved."),
        ):
            with self.subTest(url=url):
                shown = self.client.post(url, {}, follow=True).content.decode()
                self.assertIn(message, html.unescape(shown))

    def test_the_same_availability_twice(self):
        self.client.force_login(self.user)
        url = reverse("add_availability", args=["venue", self.venue.slug])
        data = {"availability_type": self.kind.pk, "is_active": "on"}
        self.client.post(url, data)
        self.assertContains(self.client.post(url, data), "already on your list")


class EventFormMessagesTest(TestCase):
    def test_an_event_ends_after_it_starts(self):
        data = {"title": "Late", "event_type": "concert", "start_datetime": "2027-06-05T19:00"}
        form = EventForm({**data, "end_datetime": "2027-06-05T18:00"})
        self.assertIn("end_datetime", form.errors)
        self.assertNotIn("end_datetime", EventForm({**data, "end_datetime": "2027-06-05T21:00"}).errors)

    def test_no_database_wording(self):
        event = make_event()
        for form in (
            EventSlotForm({"status": "pending", "sort_order": 0}, event=event),
            EventForm({"venue": make_venue().pk, "location_name": "Park"}),
        ):
            with self.subTest(form=type(form).__name__):
                self.assertNotIn("onstraint", str(form.errors))
