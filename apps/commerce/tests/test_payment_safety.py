"""Goods go out once, and only for money that has arrived."""
import hashlib
import hmac
import json
import time
from unittest import mock

from django.core import mail
from django.test import TestCase, override_settings
from django.urls import reverse

from apps.commerce.models import Order
from apps.core.models import Notification

from .helpers import (
    make_group, make_order, make_order_item, make_payable_creator, make_product,
)

SECRET = "whsec_test"


@override_settings(STRIPE_WEBHOOK_SECRET=SECRET)
class PaymentEventTest(TestCase):
    """Signed events through the real endpoint and Stripe library."""

    def setUp(self):
        self.product = make_product(
            is_digital=True, inventory_count=5, file="commerce/downloads/song.mp3",
        )
        self.order = make_order(stripe_checkout_session_id="cs_1", buyer_email="")
        self.item = make_order_item(self.order, self.product)

    def send(self, event="checkout.session.completed", secret=SECRET, **fields):
        body = json.dumps({
            "id": "evt_1", "object": "event", "type": event, "data": {"object": {
                "id": "cs_1", "object": "checkout.session", "payment_intent": "pi_1",
                "payment_status": "paid", "customer_details": {"email": "buyer@example.com"},
                **fields,
            }},
        })
        now = str(int(time.time()))
        signature = hmac.new(secret.encode(), f"{now}.{body}".encode(), hashlib.sha256).hexdigest()
        r = self.client.post(
            reverse("commerce:stripe_webhook"), body, content_type="application/json",
            HTTP_STRIPE_SIGNATURE=f"t={now},v1={signature}",
        )
        for obj in (self.order, self.item, self.product):
            obj.refresh_from_db()
        return r.status_code

    def test_paid_order_is_delivered(self):
        self.assertEqual(self.send(), 200)
        self.assertEqual(self.order.status, Order.Status.FULFILLED)
        self.assertEqual(self.order.buyer_email, "buyer@example.com")
        self.assertEqual(len([m for m in mail.outbox if m.to == ["buyer@example.com"]]), 1)

    def test_unpaid_checkout_waits_for_the_money(self):
        self.assertEqual(self.send(payment_status="unpaid"), 200)
        self.assertFalse(self.item.is_fulfilled)
        self.assertEqual(self.order.status, Order.Status.PENDING)
        self.send("checkout.session.async_payment_succeeded")
        self.assertTrue(self.item.is_fulfilled)

    def test_delayed_payment_that_fails(self):
        self.send(payment_status="unpaid")
        self.send("checkout.session.async_payment_failed", payment_status="unpaid")
        self.assertEqual(self.order.status, Order.Status.FAILED)
        self.assertFalse(self.item.is_fulfilled)

    def test_shipping_address_from_either_place(self):
        address = {"name": "Ann", "address": {"line1": "1 Main St"}}
        for fields in (
            {"shipping_details": address},
            {"collected_information": {"shipping_details": address}},
        ):
            Order.objects.update(status=Order.Status.PENDING, shipping_address=None)
            self.send(**fields)
            self.assertEqual(self.order.shipping_address, address)

    def test_repeated_event_changes_nothing(self):
        self.send()
        self.send()
        self.assertEqual(self.product.inventory_count, 4)
        self.assertEqual(len([m for m in mail.outbox if m.to == ["buyer@example.com"]]), 1)

    def test_late_repeat_does_not_undo_a_refund(self):
        self.send()
        self.send("charge.refunded", refunded=True)
        self.send()
        self.assertEqual(self.order.status, Order.Status.REFUNDED)
        self.assertFalse(self.item.is_fulfilled)

    @override_settings(ADMINS=[("Boss", "boss@example.com")])
    def test_dispute_warns_everyone_but_changes_nothing_yet(self):
        self.send()
        mail.outbox.clear()
        self.assertEqual(self.send("charge.dispute.created", status="needs_response"), 200)
        self.assertEqual(self.order.status, Order.Status.FULFILLED)
        self.assertTrue(self.item.is_fulfilled)
        self.assertEqual({m.to[0] for m in mail.outbox},
                         {"boss@example.com", self.product.creator.user.email})
        self.assertTrue(Notification.objects.filter(message__contains="please wait").exists())

    def test_lost_dispute_counts_as_a_refund(self):
        self.send()
        self.send("charge.dispute.closed", status="lost")
        self.assertEqual(self.order.status, Order.Status.REFUNDED)
        self.assertFalse(self.item.is_fulfilled)

    def test_won_dispute_leaves_the_order_alone(self):
        self.send()
        for status in ("won", "warning_closed"):
            self.send("charge.dispute.closed", status=status)
            self.assertEqual(self.order.status, Order.Status.FULFILLED)

    def test_dispute_without_a_known_payment(self):
        for payment in (None, "pi_someone_else"):
            self.assertEqual(self.send("charge.dispute.created", payment_intent=payment), 200)

    def test_seller_is_told_about_a_refund_once(self):
        self.send()
        mail.outbox.clear()
        for _ in range(2):
            self.send("charge.refunded", refunded=True)
        self.assertEqual([m.to for m in mail.outbox], [[self.product.creator.user.email]])

    def test_blank_secret_accepts_nothing(self):
        with override_settings(STRIPE_WEBHOOK_SECRET=""):
            self.assertEqual(self.send(secret=""), 400)
        self.assertEqual(self.order.status, Order.Status.PENDING)


class ShopAccessTest(TestCase):
    def buy(self, product, **data):
        with mock.patch("apps.commerce.stripe_service.create_checkout_session") as create:
            create.return_value = mock.Mock(id="cs_new", url="https://checkout.example.com/")
            r = self.client.post(reverse("commerce:create_checkout", args=[product.pk]), data)
        return r, create

    def test_quantity_must_be_available(self):
        product = make_product(creator=make_payable_creator(), inventory_count=3)
        for quantity in ("abc", "", "-1", "0", "4"):
            with self.subTest(quantity):
                r, create = self.buy(product, quantity=quantity)
                self.assertRedirects(r, product.get_absolute_url())
                create.assert_not_called()
        _, create = self.buy(product, quantity="3")
        self.assertEqual(create.call_args.kwargs["quantity"], 3)

    def test_shop_waits_for_the_profile_to_be_approved(self):
        creator = make_payable_creator(publish_status="pending")
        product = make_product(creator=creator)
        pages = (product.get_absolute_url(), make_group(creator=creator).get_absolute_url())
        for page in pages:
            self.assertEqual(self.client.get(page).status_code, 404)
        r, create = self.buy(product)
        self.assertEqual(r.status_code, 404)
        create.assert_not_called()

        self.client.force_login(creator.user)
        for page in pages:
            self.assertEqual(self.client.get(page).status_code, 200)
