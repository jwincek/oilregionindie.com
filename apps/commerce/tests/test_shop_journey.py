"""Selling something from start to finish, using the pages' own forms."""

from unittest import mock

from django.contrib.auth import get_user_model
from django.core import mail
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.urls import reverse

from apps.commerce.models import Order, OrderItem, Product, ProductGroup
from apps.core.models import Notification

from .helpers import (
    make_group, make_group_item, make_order, make_order_item, make_payable_creator,
    make_product, make_user,
)


class SellerTestCase(TestCase):
    def setUp(self):
        self.seller = make_user(email="seller@example.com")
        self.creator = make_payable_creator(user=self.seller)
        self.client.force_login(self.seller)


class AddToShopTest(SellerTestCase):
    def submit(self, url, **data):
        """Post only fields the page shows, as a browser would."""
        form = self.client.get(url).context["form"]
        page = self.client.get(url).content.decode()
        for name in data:
            self.assertIn(f'name="{name}"', page)
        self.assertNotIn("is_active", form.fields)
        return self.client.post(url, data)

    def add_product(self, **data):
        return self.submit(reverse("commerce:create_product"), **{
            "title": "Mug", "product_type": Product.ProductType.OTHER,
            "price_dollars": "12.00", "shipping_dollars": "0", **data,
        })

    def test_new_product_is_for_sale(self):
        self.add_product()
        product = Product.objects.get(title="Mug")
        self.assertTrue(product.is_active)
        self.assertContains(self.client.get(self.creator.get_absolute_url()), "Mug")

    def test_new_group_is_visible(self):
        self.submit(
            reverse("commerce:create_group"), title="Tea set",
            group_type=ProductGroup.GroupType.SET, bundle_price_dollars="30.00",
        )
        self.assertTrue(ProductGroup.objects.get(title="Tea set").is_active)

    def test_product_can_still_be_hidden(self):
        product = make_product(creator=self.creator)
        self.client.post(reverse("commerce:edit_product", args=[product.pk]), {
            "title": "Mug", "product_type": Product.ProductType.OTHER,
            "price_dollars": "12.00", "shipping_dollars": "0",
        })
        product.refresh_from_db()
        self.assertFalse(product.is_active)
        self.assertNotContains(self.client.get(self.creator.get_absolute_url()), ">Shop</h2>")

    def test_price_must_be_chargeable(self):
        self.assertContains(self.add_product(price_dollars="0"), "$0.50")
        self.assertFalse(Product.objects.exists())

    def test_download_needs_a_file(self):
        self.assertContains(self.add_product(is_digital="on"), "Add the file buyers will download")
        self.add_product(is_digital="on", file=SimpleUploadedFile("a.mp3", b"audio"), inventory_count="3")
        self.assertIsNone(Product.objects.get().inventory_count)

    def test_editing_a_download_keeps_its_file(self):
        product = make_product(creator=self.creator, is_digital=True, file="commerce/downloads/a.mp3")
        r = self.client.post(reverse("commerce:edit_product", args=[product.pk]), {
            "title": "Song", "product_type": Product.ProductType.OTHER, "is_digital": "on",
            "is_active": "on", "price_dollars": "2.00", "shipping_dollars": "0",
        })
        self.assertEqual(r.status_code, 302)
        product.refresh_from_db()
        self.assertEqual(product.file.name, "commerce/downloads/a.mp3")

    def test_group_page_offers_nothing_that_fails(self):
        group = make_group(creator=self.creator)
        make_group_item(group, make_product(creator=self.creator))
        page = self.client.get(group.get_absolute_url())
        self.assertNotContains(page, "/checkout/")
        self.assertContains(page, "contact")


class SaleTest(SellerTestCase):
    def pay(self, **product):
        self.product = make_product(creator=self.creator, title="Mug", price_cents=1200, **product)
        self.order = make_order(stripe_checkout_session_id="cs_1", buyer_email="")
        self.item = make_order_item(self.order, self.product, quantity=2)
        with mock.patch("apps.commerce.views.stripe_service.construct_webhook_event") as event:
            event.return_value = {"type": "checkout.session.completed", "data": {"object": {
                "id": "cs_1", "payment_intent": "pi_1", "payment_status": "paid",
                "customer_details": {"email": "buyer@example.com"},
            }}}
            for _ in range(2):  # Stripe can send an event twice
                self.client.post(reverse("commerce:stripe_webhook"), b"{}", content_type="application/json")
        self.order.refresh_from_db()

    def emails_to(self, address):
        return [m for m in mail.outbox if m.to == [address]]

    def test_seller_and_buyer_are_told(self):
        self.pay()
        [notice] = Notification.objects.filter(recipient=self.seller, notification_type="sale")
        self.assertIn("Please ship", notice.message)
        self.assertEqual(self.client.get(notice.url).status_code, 200)
        [email] = self.emails_to("seller@example.com")
        self.assertIn("2 x Mug", email.body)
        self.assertIn(notice.url, email.body)
        [email] = self.emails_to("buyer@example.com")
        self.assertIn("2 x Mug", email.body)

    def test_seller_of_a_download_has_nothing_to_ship(self):
        self.pay(is_digital=True, file="commerce/downloads/a.mp3")
        self.assertNotIn("ship it", self.emails_to("seller@example.com")[0].body)
        page = self.client.get(reverse("commerce:order_detail", args=[self.order.pk]))
        self.assertContains(page, "Delivered")
        self.assertNotContains(page, "Shipped")

    def test_order_pages_show_the_price_paid(self):
        self.pay()
        Product.objects.update(price_cents=9900, title="Renamed")
        for url in (reverse("commerce:order_detail", args=[self.order.pk]), reverse("commerce:my_sales")):
            page = self.client.get(url)
            self.assertContains(page, "Mug")
            self.assertNotContains(page, "$99.00")
        self.assertContains(page, "$24.00")

    def test_only_a_waiting_item_can_be_shipped(self):
        self.pay()
        url = reverse("commerce:mark_shipped", args=[self.item.pk])
        Order.objects.update(status=Order.Status.REFUNDED)
        self.client.post(url)
        self.item.refresh_from_db()
        self.assertFalse(self.item.is_fulfilled)
        Order.objects.update(status=Order.Status.PAID)
        self.client.post(url)
        self.client.post(url)
        self.assertEqual(len(self.emails_to("buyer@example.com")), 2)  # order, shipped once

    def test_guest_is_sent_to_their_email_for_the_download(self):
        self.pay(is_digital=True, file="commerce/downloads/a.mp3")
        url = reverse("commerce:checkout_success") + "?session_id=cs_1"
        self.client.logout()
        page = self.client.get(url)
        self.assertContains(page, "in your email")
        self.assertNotContains(page, reverse("commerce:download", args=[self.item.pk]))
        buyer = make_user()
        Order.objects.update(buyer_user=buyer)
        self.client.force_login(buyer)
        self.assertContains(self.client.get(url), reverse("commerce:download", args=[self.item.pk]))


class SellerDeletesAccountTest(SellerTestCase):
    def setUp(self):
        super().setUp()
        self.product = make_product(creator=self.creator, title="Mug")
        self.order = make_order(status=Order.Status.PAID)
        self.item = make_order_item(self.order, self.product)

    def delete(self):
        self.client.post(reverse("delete_account"), {"confirm": "DELETE"})
        return not get_user_model().objects.filter(pk=self.seller.pk).exists()

    def test_not_while_a_buyer_is_waiting(self):
        self.assertFalse(self.delete())
        self.assertContains(self.client.get(reverse("preferences")), "shipped")

    def test_past_orders_stay_with_their_title(self):
        OrderItem.objects.update(is_fulfilled=True)
        self.assertTrue(self.delete())
        self.item.refresh_from_db()
        self.assertIsNone(self.item.product)
        self.assertEqual(str(self.item), f"1x Mug in Order {self.order.pk}")
        self.assertEqual(self.client.get(
            reverse("commerce:checkout_success") + "?session_id=cs_test_fake").status_code, 200)

    def test_an_abandoned_checkout_does_not_block_it(self):
        Order.objects.update(status=Order.Status.PENDING)
        self.assertTrue(self.delete())
