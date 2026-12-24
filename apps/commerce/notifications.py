"""What buyers and sellers are told about an order."""

from django.conf import settings
from django.core.mail import send_mail
from django.urls import reverse

from apps.core.models import Notification
from apps.core.site_url import site_url


def _send(subject, body, recipient):
    send_mail(
        subject=f"[{settings.WAGTAIL_SITE_NAME}] {subject}",
        message=f"{body}\n\n{settings.WAGTAIL_SITE_NAME}",
        from_email=None,
        recipient_list=[recipient],
        fail_silently=True,
    )


def _item_lines(items):
    return "\n".join(f"- {item.quantity} x {item.title}" for item in items)


def notify_sellers(order):
    """Tell each seller what they sold, and whether they have to ship it."""
    by_seller = {}
    for item in order.items.select_related("creator__user", "product"):
        if item.creator and item.creator.user:
            by_seller.setdefault(item.creator.user, []).append(item)
    for seller, items in by_seller.items():
        url = reverse("commerce:order_detail", args=[order.pk])
        to_ship = [item for item in items if not item.is_fulfilled]
        Notification.objects.create(
            recipient=seller,
            notification_type=Notification.NotificationType.SALE,
            message=f"You sold {', '.join(item.title for item in items)}"[:450]
                    + (". Please ship it." if to_ship else ""),
            url=url,
        )
        _send(
            "You made a sale!",
            f"You sold:\n\n{_item_lines(items)}\n\n"
            + (
                "Please ship it, then mark it as shipped so the buyer is told. "
                "The address is on the order page:" if to_ship
                else "The buyer has their download, so there is nothing to do. The order:"
            )
            + f"\n{site_url(url)}",
            seller.email,
        )


def confirm_physical_items(order):
    """Tell the buyer their order arrived. Downloads have their own email."""
    items = [i for i in order.items.select_related("product") if i.product and not i.is_fulfilled]
    if items and order.buyer_email:
        _send(
            "We have your order",
            f"Thanks for your purchase! You ordered:\n\n{_item_lines(items)}\n\n"
            "The seller has been told, and we'll email you when it ships.",
            order.buyer_email,
        )
