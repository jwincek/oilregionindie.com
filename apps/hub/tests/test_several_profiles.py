"""One account with a personal profile and the bands it runs."""

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.test import TestCase
from django.urls import reverse

from apps.commerce.tests.helpers import (
    make_group, make_order, make_order_item, make_product,
)
from apps.core.models import Report
from apps.creators.models import CreatorProfile
from apps.creators.tests.helpers import make_band, make_collective, make_creator, make_user
from apps.events.models import Event
from apps.events.tests.test_locations_status import form_data as event_form_data

User = get_user_model()


class SeveralProfilesTestCase(TestCase):
    def setUp(self):
        self.user = make_user()
        self.band = make_band(user=self.user, display_name="The Derricks")
        self.solo = make_creator(user=self.user, display_name="Dana Solo")
        self.client.force_login(self.user)


class OwnershipTest(SeveralProfilesTestCase):
    def test_a_second_personal_profile_is_refused(self):
        with self.assertRaises(IntegrityError), transaction.atomic():
            make_creator(user=self.user, display_name="Another Solo")

    def test_an_admin_is_told_why(self):
        other = make_creator(user=None, display_name="Unclaimed")
        other.user = self.user
        with self.assertRaisesMessage(ValidationError, "already has a personal profile"):
            other.full_clean()

    def test_unclaimed_personal_profiles_are_not_limited(self):
        for name in ("First", "Second"):
            CreatorProfile.objects.create(user=None, display_name=name)

    def test_the_personal_profile_is_the_main_one(self):
        self.assertEqual(CreatorProfile.main_for(self.user), self.solo)
        self.assertEqual(list(CreatorProfile.owned_by(self.user)), [self.solo, self.band])
        self.solo.delete()
        self.assertEqual(CreatorProfile.main_for(self.user), self.band)
        self.assertIsNone(CreatorProfile.main_for(make_user()))


class SetupAndEditTest(SeveralProfilesTestCase):
    def post_setup(self, **data):
        return self.client.post(reverse("creators:setup"), {
            "display_name": "New Page", "profile_type": "band", **data})

    def test_another_band_can_be_added(self):
        self.post_setup(profile_type="collective")
        page = CreatorProfile.objects.get(display_name="New Page")
        self.assertEqual(page.user, self.user)
        self.assertEqual(page.publish_status, "draft")

    def test_another_personal_profile_is_refused_with_a_reason(self):
        response = self.post_setup(profile_type="individual")
        self.assertContains(response, "An account can have one personal profile")
        self.assertFalse(CreatorProfile.objects.filter(display_name="New Page").exists())

    def test_someone_with_only_a_band_can_add_a_personal_profile(self):
        self.solo.delete()
        self.post_setup(profile_type="individual")
        self.assertEqual(CreatorProfile.main_for(self.user).display_name, "New Page")

    def test_a_band_cannot_be_turned_into_a_second_personal_profile(self):
        url = reverse("creators:edit", args=[self.band.slug])
        data = {"display_name": "The Derricks", "profile_type": "individual"}
        self.assertContains(self.client.post(url, data), "An account can have one personal profile")
        # A manager is held to what the owner has, not to what they have.
        manager = make_user()
        self.band.managers.add(manager)
        self.client.force_login(manager)
        self.assertContains(self.client.post(url, data), "An account can have one personal profile")

    def test_the_personal_profile_stays_personal_when_saved(self):
        response = self.client.post(reverse("creators:edit"), {
            "display_name": "Dana Renamed", "profile_type": "individual"})
        self.assertEqual(response.status_code, 302)
        self.solo.refresh_from_db()
        self.assertEqual(self.solo.display_name, "Dana Renamed")

    def test_the_menu_lists_each_page(self):
        response = self.client.get(reverse("events:listing"))
        self.assertContains(response, "Edit The Derricks")
        self.assertContains(response, "Edit Dana Solo")
        self.assertNotContains(response, "Create Profile")


class OrganizerTest(SeveralProfilesTestCase):
    def create(self, **data):
        response = self.client.post(reverse("events:create"), event_form_data(**data))
        self.assertEqual(response.status_code, 302)
        return Event.objects.latest("created_at")

    def test_the_organizer_can_be_chosen(self):
        self.assertContains(self.client.get(reverse("events:create")), "Who is organizing this?")
        self.assertEqual(self.create(organizer=self.band.pk).organizing_creator, self.band)
        self.assertIsNone(self.create(organizer="").organizing_creator)

    def test_an_unpublished_organizer_is_not_named_to_search_engines(self):
        event = self.create(organizer=self.band.pk)
        self.assertEqual(event.structured_data()["organizer"]["name"], "The Derricks")
        self.band.publish_status = "draft"
        self.band.save()
        event = Event.objects.get(pk=event.pk)
        self.assertNotIn("organizer", event.structured_data())

    def test_a_strangers_page_cannot_be_chosen(self):
        other = make_band(display_name="Not Yours")
        response = self.client.post(
            reverse("events:create"), event_form_data(organizer=other.pk))
        self.assertEqual(response.status_code, 200)
        self.assertFalse(Event.objects.exists())

    def test_one_profile_is_used_without_asking(self):
        self.band.delete()
        self.assertNotContains(self.client.get(reverse("events:create")), "Who is organizing this?")
        self.assertEqual(self.create().organizing_creator, self.solo)

    def test_a_manager_can_choose_the_band_but_it_is_not_assumed(self):
        manager = make_user()
        self.band.managers.add(manager)
        self.client.force_login(manager)
        response = self.client.get(reverse("events:create"))
        self.assertIsNone(response.context["form"]["organizer"].value())
        self.assertEqual(self.create(organizer=self.band.pk).organizing_creator, self.band)


class ShopTest(SeveralProfilesTestCase):
    def setUp(self):
        super().setUp()
        self.print = make_product(self.solo, title="Solo Print")
        self.shirt = make_product(self.band, title="Band Shirt")

    def test_each_profile_has_its_own_shop(self):
        main = self.client.get(reverse("commerce:my_products"))
        self.assertContains(main, "Solo Print")
        self.assertNotContains(main, "Band Shirt")
        band = self.client.get(reverse("commerce:my_products", args=[self.band.slug]))
        self.assertContains(band, "Band Shirt")
        self.assertNotContains(band, "Solo Print")
        self.assertContains(band, 'aria-label="Your shops"')

    def test_a_new_product_goes_in_the_chosen_shop(self):
        url = reverse("commerce:create_product", args=[self.band.slug])
        response = self.client.post(url, {
            "title": "Tour Poster", "product_type": "merch", "price_dollars": "10.00"})
        self.assertRedirects(response, reverse("commerce:my_products", args=[self.band.slug]))
        self.assertTrue(self.band.products.filter(title="Tour Poster").exists())

    def test_products_and_orders_of_every_own_page_open(self):
        item = make_order_item(make_order(), self.shirt)
        group = make_group(self.band)
        for url in (
            reverse("commerce:edit_product", args=[self.shirt.pk]),
            reverse("commerce:order_detail", args=[item.order.pk]),
            reverse("commerce:edit_group", args=[group.pk]),
            reverse("commerce:my_sales", args=[self.band.slug]),
            reverse("commerce:create_group", args=[self.band.slug]),
            reverse("commerce:connect_setup", args=[self.band.slug]),
        ):
            with self.subTest(url=url):
                self.assertEqual(self.client.get(url).status_code, 200)

    def test_a_group_only_takes_products_of_its_own_page(self):
        group = make_group(self.band)
        response = self.client.get(reverse("commerce:group_items", args=[group.pk]))
        self.assertContains(response, "Band Shirt")
        self.assertNotContains(response, "Solo Print")
        response = self.client.post(
            reverse("commerce:add_group_item", args=[group.pk]), {"product_id": self.print.pk})
        self.assertEqual(response.status_code, 404)

    def test_managers_and_strangers_stay_out(self):
        item = make_order_item(make_order(), self.shirt)
        manager = make_user()
        make_creator(user=manager)
        self.band.managers.add(manager)
        for user in (manager, make_user()):
            self.client.force_login(user)
            for url in (
                reverse("commerce:my_products", args=[self.band.slug]),
                reverse("commerce:create_product", args=[self.band.slug]),
                reverse("commerce:my_sales", args=[self.band.slug]),
                reverse("commerce:create_group", args=[self.band.slug]),
                reverse("commerce:connect_setup", args=[self.band.slug]),
                reverse("commerce:connect_onboarding", args=[self.band.slug]),
                reverse("commerce:connect_return", args=[self.band.slug]),
                reverse("commerce:stripe_dashboard", args=[self.band.slug]),
                reverse("commerce:edit_product", args=[self.shirt.pk]),
                reverse("commerce:order_detail", args=[item.order.pk]),
            ):
                with self.subTest(url=url):
                    self.assertEqual(self.client.get(url).status_code, 404)


class TakingOverTest(SeveralProfilesTestCase):
    def test_a_bandmate_with_a_personal_profile_can_take_over_the_band(self):
        bandmate = make_user()
        make_creator(user=bandmate)
        self.band.managers.add(bandmate)
        self.client.post(reverse("delete_account"), {
            "confirm": "DELETE", f"page-creator-{self.band.pk}": bandmate.pk})
        self.band.refresh_from_db()
        self.assertEqual(self.band.user, bandmate)
        self.assertFalse(User.objects.filter(pk=self.user.pk).exists())

    def test_a_claim_mentions_a_personal_profile_only_if_it_is_in_the_way(self):
        band = make_collective(user=None, display_name="Unclaimed Group")
        CreatorProfile.objects.filter(pk=band.pk).update(user=None)
        person = CreatorProfile.objects.create(
            user=None, display_name="Unclaimed Person", publish_status="published")
        for page in (band, person):
            self.client.post(reverse("request_claim", args=["creator", page.slug]))
        claims = Report.objects.filter(content_type="profile")
        self.assertNotIn("already have", claims.get(content_id=band.slug).reason)
        self.assertIn("already have a personal profile", claims.get(content_id=person.slug).reason)
