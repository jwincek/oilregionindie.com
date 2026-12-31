"""The Featured section of a venue's page, for merch and the like."""
import io

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.urls import reverse
from PIL import Image

from apps.core.models import BlockedWord, Notification, ProfileChange
from apps.core.suspension import set_suspended
from apps.venues.models import FeaturedItem

from .helpers import make_user, make_venue


def photo():
    data = io.BytesIO()
    Image.new("RGB", (20, 20), "red").save(data, "PNG")
    return SimpleUploadedFile("mug.png", data.getvalue(), content_type="image/png")


class FeaturedTest(TestCase):
    def setUp(self):
        self.owner = make_user()
        self.venue = make_venue(user=self.owner)
        self.add_url = reverse("venues:add_featured_item", args=[self.venue.slug])
        self.client.force_login(self.owner)

    def add(self, **data):
        data = {"name": "Zucchini mug", "image": photo(), "sort_order": 0, **data}
        return self.client.post(self.add_url, data)

    def url(self, name, item, venue=None):
        return reverse(f"venues:{name}_featured_item", args=[(venue or self.venue).slug, item.pk])

    def page(self):
        self.client.logout()
        return self.client.get(self.venue.get_absolute_url())

    def test_visitors_see_the_item(self):
        self.assertNotContains(self.page(), ">Featured</h2>")
        self.client.force_login(self.owner)
        r = self.add(description="Holds <b>soup</b>", price_dollars="12.29",
                     where="Ask at the bar", link="https://shop.example.com/mug")
        self.assertRedirects(r, reverse("venues:featured", args=[self.venue.slug]))
        page = self.page()
        for text in ("Zucchini mug", "$12.29", "Holds &lt;b&gt;soup", "Ask at the bar",
                     'href="https://shop.example.com/mug"'):
            self.assertContains(page, text)

    def test_it_stays_on_the_venue_page(self):
        self.venue.followers.add(make_user().profile)
        self.add()
        self.client.logout()
        for path in ("/venues/", "/search/?q=zucchini", "/events/", "/map/", "/feeds/events/"):
            with self.subTest(path=path):
                self.assertNotContains(self.client.get(path, follow=True), "Zucchini mug")
        self.assertFalse(Notification.objects.exists())

    def test_a_photo_is_required_and_has_to_be_one(self):
        self.assertContains(self.add(image=""), "This field is required")
        self.add(image=SimpleUploadedFile("mug.png", b"<script>", content_type="image/png"))
        self.assertFalse(FeaturedItem.objects.exists())

    def test_editing_keeps_the_photo_and_can_remove_the_price(self):
        self.add(price_dollars="5")
        item = FeaturedItem.objects.get()
        self.assertContains(self.client.get(self.url("edit", item)), 'value="5.00"')
        self.client.post(self.url("edit", item), {"name": "Cup", "sort_order": 1})
        edited = FeaturedItem.objects.get()
        self.assertEqual((edited.name, edited.price_cents, edited.image.name), ("Cup", None, item.image.name))

    def test_no_more_than_six(self):
        for n in range(6):
            FeaturedItem.objects.create(venue=self.venue, name=f"Item {n}", image="a.png")
        self.assertRedirects(self.add(), reverse("venues:featured", args=[self.venue.slug]))
        self.assertEqual(self.venue.featured_items.count(), 6)

    def test_blocked_words_are_refused(self):
        BlockedWord.objects.create(word="badword")
        for field in ("name", "description", "where"):
            with self.subTest(field=field):
                self.assertContains(self.add(**{field: "badword"}), "Code of Conduct")

    def test_bad_links_are_refused(self):
        self.add(link="javascript:alert(1)")
        self.assertFalse(FeaturedItem.objects.exists())

    def test_admins_hear_about_a_new_link(self):
        self.add(link="https://shop.example.com/mug")
        self.assertIn("shop.example.com", str(ProfileChange.objects.values()))

    def test_only_the_owner_and_managers(self):
        self.add()
        item = FeaturedItem.objects.get()
        self.client.force_login(make_user())
        self.assertEqual(self.add().status_code, 403)
        self.assertEqual(self.client.get(reverse("venues:featured", args=[self.venue.slug])).status_code, 403)
        for name in ("edit", "delete"):
            self.assertEqual(self.client.post(self.url(name, item)).status_code, 403)
        # Owning another venue is no way in.
        other = make_user()
        own = make_venue(user=other, name="Other")
        self.client.force_login(other)
        for name in ("edit", "delete"):
            self.assertEqual(self.client.post(self.url(name, item, own)).status_code, 404)
        self.venue.managers.add(other)
        self.assertEqual(self.client.post(self.url("delete", item)).status_code, 302)
        self.assertFalse(FeaturedItem.objects.exists())

    def test_a_suspended_owners_items_are_hidden(self):
        self.add()
        set_suspended(self.owner.profile, True)
        self.assertEqual(self.page().status_code, 404)
