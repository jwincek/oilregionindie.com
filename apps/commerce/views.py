import json
import logging
import uuid

from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.core import signing
from django.core.exceptions import ValidationError
from django.db import transaction
from django.http import FileResponse, Http404, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_POST

from django.contrib import messages

from apps.core.inline_forms import render_inline_form
from apps.creators.models import CreatorProfile

from . import stripe_service
from .forms import ProductForm, ProductGroupForm, ProductImageForm
from .models import Order, OrderItem, Product, ProductGroup, ProductGroupItem, ProductImage
from .notifications import (
    confirm_physical_items, notify_admins_of_dispute, notify_sellers, tell_sellers,
)

logger = logging.getLogger(__name__)

MAX_QUANTITY = 100


def _require_visible_shop(request, creator):
    """A creator's shop goes public with their profile, once it is approved."""
    if not creator.is_published and not creator.can_be_edited_by(request.user):
        raise Http404


@require_GET
def product_detail(request, creator_slug, product_slug):
    """Product detail page."""
    product = get_object_or_404(
        Product.objects.select_related("creator"),
        creator__slug=creator_slug,
        slug=product_slug,
        is_active=True,
    )
    _require_visible_shop(request, product.creator)
    return render(request, "commerce/product_detail.html", {"product": product})


@require_POST
def create_checkout(request, product_id):
    """Create a Stripe Checkout Session and redirect to it."""
    product = get_object_or_404(
        Product, id=product_id, is_active=True, creator__publish_status="published",
    )

    if not product.creator.can_accept_payments:
        return render(request, "commerce/payment_unavailable.html", {"product": product})

    if not product.in_stock:
        return render(request, "commerce/out_of_stock.html", {"product": product})

    try:
        quantity = int(request.POST.get("quantity", 1))
    except ValueError:
        quantity = 0
    available = product.inventory_count
    limit = MAX_QUANTITY if available is None else min(available, MAX_QUANTITY)
    if not 1 <= quantity <= limit:
        messages.error(request, f"Please choose a quantity from 1 to {limit}.")
        return redirect(product.get_absolute_url())
    buyer_email = request.user.email if request.user.is_authenticated else None

    success_url = request.build_absolute_uri(
        reverse("commerce:checkout_success") + "?session_id={CHECKOUT_SESSION_ID}"
    )
    cancel_url = request.build_absolute_uri(product.get_absolute_url())

    try:
        session = stripe_service.create_checkout_session(
            product=product,
            quantity=quantity,
            success_url=success_url,
            cancel_url=cancel_url,
            buyer_email=buyer_email,
        )

        # Create pending order with item
        fee_percent = settings.STRIPE_PLATFORM_FEE_PERCENT
        shipping = product.shipping_cents if not product.is_digital else 0
        subtotal = product.price_cents * quantity + shipping
        item_fee = int(product.price_cents * quantity * fee_percent / 100)

        order = Order.objects.create(
            buyer_email=buyer_email or "",
            buyer_user=request.user if request.user.is_authenticated else None,
            stripe_checkout_session_id=session.id,
            total_cents=subtotal,
            platform_fee_cents=item_fee,
            status=Order.Status.PENDING,
        )
        OrderItem.objects.create(
            order=order,
            creator=product.creator,
            product=product,
            quantity=quantity,
            unit_price_cents=product.price_cents,
            platform_fee_cents=item_fee,
        )

        return redirect(session.url)

    except Exception:
        logger.exception("Failed to create checkout session")
        return render(request, "commerce/checkout_error.html", {"product": product})


@require_GET
def checkout_success(request):
    """Post-checkout success page."""
    session_id = request.GET.get("session_id")
    order = None
    if session_id:
        order = Order.objects.filter(stripe_checkout_session_id=session_id).first()
    return render(request, "commerce/checkout_success.html", {"order": order})


DOWNLOAD_TOKEN_SALT = "commerce.download"


def download_token(item_pk):
    """Signed download credential embedded in fulfillment emails."""
    return signing.dumps(str(item_pk), salt=DOWNLOAD_TOKEN_SALT)


def _serve_download(item):
    """Stream a digital file if the item is currently fulfilled.

    Both download routes funnel through here, so revoking fulfillment
    (e.g. on refund) cuts off tokened links and logged-in buyers alike.
    """
    from django.http import FileResponse, Http404

    if not item.is_fulfilled or not item.product or not item.product.is_digital or not item.product.file:
        raise Http404

    item.download_count += 1
    item.save(update_fields=["download_count"])

    return FileResponse(
        item.product.file.open("rb"),
        as_attachment=True,
        filename=item.product.file.name.split("/")[-1],
    )


@login_required
def download(request, item_pk):
    """Serve a digital product file to a logged-in buyer."""
    item = get_object_or_404(
        OrderItem.objects.select_related("order", "product"),
        pk=item_pk,
    )

    # Verify the user owns this order
    if item.order.buyer_user != request.user:
        from django.http import Http404
        raise Http404

    return _serve_download(item)


@require_GET
def download_by_token(request, token):
    """Serve a digital purchase via the signed link from the fulfillment
    email. Guest buyers have no account to log into, so the email is the
    credential — possession of the token proves control of the inbox the
    purchase receipt went to.
    """
    from django.http import Http404

    try:
        item_pk = signing.loads(token, salt=DOWNLOAD_TOKEN_SALT)
    except signing.BadSignature:
        raise Http404

    item = get_object_or_404(
        OrderItem.objects.select_related("order", "product"),
        pk=item_pk,
    )
    return _serve_download(item)


@csrf_exempt
@require_POST
def stripe_webhook(request):
    """Handle Stripe webhook events."""
    payload = request.body
    sig_header = request.META.get("HTTP_STRIPE_SIGNATURE", "")

    try:
        event = stripe_service.construct_webhook_event(payload, sig_header)
    except Exception:
        logger.exception("Webhook signature verification failed")
        return HttpResponse(status=400)

    if event["type"] in (
        "checkout.session.completed", "checkout.session.async_payment_succeeded",
    ):
        session = event["data"]["object"]
        _handle_checkout_completed(session)
    elif event["type"] == "checkout.session.async_payment_failed":
        _handle_async_payment_failed(event["data"]["object"])
    elif event["type"] == "payment_intent.payment_failed":
        intent = event["data"]["object"]
        _handle_payment_failed(intent)
    elif event["type"] == "charge.refunded":
        charge = event["data"]["object"]
        _handle_charge_refunded(charge)
    elif event["type"] == "charge.dispute.created":
        _handle_dispute_opened(event["data"]["object"])
    elif event["type"] == "charge.dispute.closed":
        _handle_dispute_closed(event["data"]["object"])

    return HttpResponse(status=200)


def _handle_checkout_completed(session):
    """
    Fulfil an order once its payment has arrived.

    Some payment methods, such as bank debits, finish checkout before the
    money does. Stripe says so with payment_status "unpaid" and sends
    async_payment_succeeded later.
    """
    if session.get("payment_status") == "unpaid":
        logger.info("Checkout %s finished; waiting for its payment", session["id"])
        return

    with transaction.atomic():
        # Stripe can deliver an event more than once, or late. The lock and
        # the status check keep a repeat from taking stock twice or giving
        # back access that a refund removed.
        order = Order.objects.select_for_update().filter(
            stripe_checkout_session_id=session["id"],
            status__in=[Order.Status.PENDING, Order.Status.FAILED],
        ).first()
        if order is None:
            return

        order.stripe_payment_id = session.get("payment_intent") or ""
        customer = session.get("customer_details") or {}
        order.buyer_email = customer.get("email") or order.buyer_email

        # Store shipping address for physical items
        # (newer Stripe API versions nest it under collected_information)
        collected = session.get("collected_information") or {}
        shipping = session.get("shipping_details") or collected.get("shipping_details")
        if shipping:
            order.shipping_address = shipping

        # Process each item: auto-fulfill digital, decrement inventory for physical
        all_fulfilled = True
        for item in order.items.select_related("product").all():
            product = item.product
            if product is None:
                # Deleted while the buyer was paying, so someone has to refund it.
                all_fulfilled = False
                logger.error("Order %s was paid for a product that is gone", order.id)
                continue

            if product.is_digital:
                item.is_fulfilled = True
                item.fulfilled_at = timezone.now()
                item.save(update_fields=["is_fulfilled", "fulfilled_at"])
            else:
                all_fulfilled = False

            if product.inventory_count is not None:
                product.inventory_count = max(0, product.inventory_count - item.quantity)
                product.save(update_fields=["inventory_count"])

        order.status = Order.Status.FULFILLED if all_fulfilled else Order.Status.PAID
        order.save()

    logger.info("Order %s marked as %s", order.id, order.status)
    _send_download_email(order)
    confirm_physical_items(order)
    notify_sellers(order)


def _handle_async_payment_failed(session):
    """A delayed payment, such as a bank debit, did not go through."""
    Order.objects.filter(
        stripe_checkout_session_id=session["id"], status=Order.Status.PENDING,
    ).update(status=Order.Status.FAILED)


def _send_download_email(order):
    """Email signed download links for fulfilled digital items.

    This is the delivery step for digital goods — and the only download
    path guest buyers have, since the tokened link needs no account.
    """
    digital_items = [
        item for item in order.items.select_related("product").all()
        if item.is_fulfilled and item.product and item.product.is_digital and item.product.file
    ]
    if not digital_items or not order.buyer_email:
        return

    from django.core.mail import send_mail

    site_name = getattr(settings, "WAGTAIL_SITE_NAME", "Oil Region Creative Hub")
    base_url = settings.WAGTAILADMIN_BASE_URL.rstrip("/")
    lines = [
        f"- {item.product.title}: "
        f"{base_url}{reverse('commerce:download_token', args=[download_token(item.pk)])}"
        for item in digital_items
    ]
    send_mail(
        subject=f"[{site_name}] Your downloads are ready",
        message=(
            "Thanks for your purchase! Your files are ready:\n\n"
            + "\n".join(lines)
            + "\n\nKeep this email — the links above are your access to the files.\n\n"
            + site_name
        ),
        from_email=None,
        recipient_list=[order.buyer_email],
        fail_silently=True,
    )


def _handle_payment_failed(intent):
    """
    Mark a waiting order as failed. Stripe can deliver events late or out of
    order, so this must never undo an order that was paid, shipped or refunded.
    """
    orders = Order.objects.filter(
        stripe_payment_id=intent["id"], status=Order.Status.PENDING,
    )
    orders.update(status=Order.Status.FAILED)


def _handle_charge_refunded(charge):
    """Mark a fully refunded order and revoke digital download access.

    Stripe sends charge.refunded for partial refunds too; the charge's
    "refunded" flag is only true when the full amount was returned, and
    partial refunds deliberately leave the order untouched.
    """
    if not charge.get("refunded"):
        logger.info(
            "Partial refund on charge %s — order left unchanged", charge.get("id")
        )
        return

    payment_intent = charge.get("payment_intent")
    if not payment_intent:
        return

    order = Order.objects.filter(stripe_payment_id=payment_intent).first()
    if order is None:
        logger.warning("charge.refunded for unknown payment_intent %s", payment_intent)
        return
    _take_back(order, "An order was refunded")


def _take_back(order, reason):
    """The buyer has their money again, so end downloads and stop shipping."""
    if order.status == Order.Status.REFUNDED:
        return
    order.status = Order.Status.REFUNDED
    order.save(update_fields=["status", "updated_at"])
    order.items.update(is_fulfilled=False)
    logger.info("Order %s refunded; download access revoked", order.id)
    tell_sellers(order, reason, "If you haven't shipped it, please don't.")


def _disputed_order(dispute):
    payment_intent = dispute.get("payment_intent")
    order = payment_intent and Order.objects.filter(stripe_payment_id=payment_intent).first()
    if not order:
        logger.warning("Dispute %s is for an unknown payment", dispute.get("id"))
    return order


def _handle_dispute_opened(dispute):
    """A buyer asked their bank for the money back. Nothing is decided yet."""
    order = _disputed_order(dispute)
    if order:
        notify_admins_of_dispute(order)
        tell_sellers(
            order, "A buyer disputed a payment",
            "If you haven't shipped it, please wait. We'll tell you how it ends.",
        )


def _handle_dispute_closed(dispute):
    order = _disputed_order(dispute)
    if not order or order.status == Order.Status.REFUNDED:
        return
    if dispute.get("status") == "lost":
        _take_back(order, "The buyer won a payment dispute")
    else:
        tell_sellers(
            order, "A payment dispute is over",
            "The payment stands. If you still have to ship it, you can now.",
        )


# ---------------------------------------------------------------------------
# Creator product management
# ---------------------------------------------------------------------------


@login_required
def my_products(request):
    """List the current creator's products."""
    if not hasattr(request.user, "creator_profile"):
        messages.info(request, "Create a creator profile first to manage products.")
        return redirect("creators:setup")
    profile = request.user.creator_profile
    products = profile.products.order_by("-created_at")
    groups = profile.product_groups.prefetch_related("items").order_by("-created_at")
    return render(request, "commerce/my_products.html", {
        "profile": profile,
        "products": products,
        "groups": groups,
    })


@login_required
def create_product(request):
    """Create a new product."""
    if not hasattr(request.user, "creator_profile"):
        return redirect("creators:setup")
    profile = request.user.creator_profile

    if request.method == "POST":
        form = ProductForm(request.POST, request.FILES)
        if form.is_valid():
            product = form.save(commit=False)
            product.creator = profile
            product.save()
            messages.success(request, f'"{product.title}" created.')
            return redirect("commerce:my_products")
    else:
        form = ProductForm()

    return render(request, "commerce/product_form.html", {
        "form": form,
        "profile": profile,
    })


@login_required
def edit_product(request, pk):
    """Edit an existing product."""
    if not hasattr(request.user, "creator_profile"):
        return redirect("creators:setup")
    profile = request.user.creator_profile
    product = get_object_or_404(Product, pk=pk, creator=profile)

    if request.method == "POST":
        form = ProductForm(request.POST, request.FILES, instance=product)
        if form.is_valid():
            form.save()
            messages.success(request, f'"{product.title}" updated.')
            return redirect("commerce:my_products")
    else:
        form = ProductForm(instance=product)

    return render(request, "commerce/product_form.html", {
        "form": form,
        "profile": profile,
        "product": product,
    })


@login_required
@require_GET
def product_file(request, name):
    """Let a seller, or staff, open the file attached to a product."""
    products = Product.objects.filter(file=name)
    if not request.user.is_staff:
        products = products.filter(creator__user=request.user)
    product = products.first()
    if product is None:
        raise Http404
    return FileResponse(product.file.open("rb"), as_attachment=True)


@login_required
def my_sales(request):
    """Show orders containing the current creator's products."""
    if not hasattr(request.user, "creator_profile"):
        return redirect("creators:setup")
    profile = request.user.creator_profile
    items = OrderItem.objects.filter(
        creator=profile,
        order__status__in=[Order.Status.PAID, Order.Status.FULFILLED, Order.Status.PARTIALLY_FULFILLED],
    ).select_related("order", "product").order_by("-order__created_at")

    return render(request, "commerce/my_sales.html", {
        "profile": profile,
        "items": items,
    })


@login_required
def order_detail(request, pk):
    """Creator view of a specific order's items."""
    if not hasattr(request.user, "creator_profile"):
        return redirect("creators:setup")
    profile = request.user.creator_profile

    order = get_object_or_404(Order, pk=pk)
    items = order.items.filter(creator=profile).select_related("product")
    if not items.exists():
        from django.http import Http404
        raise Http404

    return render(request, "commerce/order_detail.html", {
        "order": order,
        "items": items,
        "profile": profile,
    })


@login_required
@require_POST
def mark_shipped(request, item_pk):
    """Mark an order item as shipped with optional tracking number."""
    if not hasattr(request.user, "creator_profile"):
        from django.http import HttpResponseForbidden
        return HttpResponseForbidden()

    item = get_object_or_404(OrderItem, pk=item_pk, creator=request.user.creator_profile)
    if item.is_fulfilled or not item.order.can_ship:
        messages.error(request, "Only an item that is paid for and still waiting can be marked as shipped.")
        return redirect("commerce:order_detail", pk=item.order.pk)
    tracking = " ".join(request.POST.get("tracking_number", "").split())[:255]

    item.is_fulfilled = True
    item.fulfilled_at = timezone.now()
    item.tracking_number = tracking
    item.save(update_fields=["is_fulfilled", "fulfilled_at", "tracking_number"])

    # Check if all items in the order are fulfilled
    order = item.order
    if not order.items.filter(is_fulfilled=False).exists():
        order.status = Order.Status.FULFILLED
        order.save(update_fields=["status"])

    # Notify the buyer
    if order.buyer_email:
        from django.core.mail import send_mail
        site_name = getattr(settings, "WAGTAIL_SITE_NAME", "Oil Region Creative Hub")
        tracking_line = f"\nTracking number: {tracking}\n" if tracking else ""
        send_mail(
            subject=f"[{site_name}] Your order has shipped!",
            message=(
                f"Good news — {item.title} from {item.creator.display_name} has shipped!\n"
                f"{tracking_line}\n"
                f"If you have questions, contact the creator directly.\n\n"
                f"{site_name}"
            ),
            from_email=None,
            recipient_list=[order.buyer_email],
            fail_silently=True,
        )

    messages.success(request, f'"{item.title}" marked as shipped.')
    return redirect("commerce:order_detail", pk=order.pk)


# ---------------------------------------------------------------------------
# Product image management (HTMX)
# ---------------------------------------------------------------------------


def _get_owned_product(request, pk):
    """Get a product the current user owns."""
    if not hasattr(request.user, "creator_profile"):
        return None
    return get_object_or_404(Product, pk=pk, creator=request.user.creator_profile)


@login_required
def product_images(request, pk):
    """List product images (HTMX partial)."""
    product = _get_owned_product(request, pk)
    if not product:
        from django.http import HttpResponseForbidden
        return HttpResponseForbidden()
    return render(request, "commerce/_product_images.html", {
        "product": product,
        "images": product.images.all(),
    })


@login_required
def add_product_image(request, pk):
    """Add an image to a product via HTMX."""
    product = _get_owned_product(request, pk)
    if not product:
        from django.http import HttpResponseForbidden
        return HttpResponseForbidden()

    if request.method == "POST":
        form = ProductImageForm(request.POST, request.FILES)
        if form.is_valid():
            img = form.save(commit=False)
            img.product = product
            img.save()
            return render(request, "commerce/_product_images.html", {
                "product": product,
                "images": product.images.all(),
            })
    else:
        next_order = product.images.count()
        form = ProductImageForm(initial={"sort_order": next_order})

    return render_inline_form(request, "commerce/_product_image_form.html", {
        "form": form,
        "product": product,
    })


@login_required
@require_POST
def delete_product_image(request, pk, image_pk):
    """Delete a product image via HTMX."""
    product = _get_owned_product(request, pk)
    if not product:
        from django.http import HttpResponseForbidden
        return HttpResponseForbidden()
    img = get_object_or_404(ProductImage, pk=image_pk, product=product)
    img.delete()
    return render(request, "commerce/_product_images.html", {
        "product": product,
        "images": product.images.all(),
    })


@login_required
@require_POST
def mark_sold(request, pk):
    """Mark a product as sold out (set inventory to 0)."""
    product = _get_owned_product(request, pk)
    if not product:
        from django.http import HttpResponseForbidden
        return HttpResponseForbidden()
    product.inventory_count = 0
    product.save(update_fields=["inventory_count", "updated_at"])
    messages.success(request, f'"{product.title}" marked as sold out.')
    return redirect("commerce:my_products")


@login_required
@require_POST
def restock(request, pk):
    """Restock a product (set inventory to a specified amount, or unlimited)."""
    product = _get_owned_product(request, pk)
    if not product:
        from django.http import HttpResponseForbidden
        return HttpResponseForbidden()
    quantity = request.POST.get("quantity", "").strip()
    if quantity == "" or quantity == "unlimited":
        product.inventory_count = None
    else:
        try:
            product.inventory_count = max(0, int(quantity))
            product.clean_fields(exclude=[
                f.name for f in product._meta.fields if f.name != "inventory_count"
            ])
        except (ValueError, ValidationError):
            messages.error(request, "Enter a whole number, or leave it blank for unlimited.")
            return redirect("commerce:my_products")
    product.save(update_fields=["inventory_count", "updated_at"])
    messages.success(request, f'"{product.title}" inventory updated.')
    return redirect("commerce:my_products")


# ---------------------------------------------------------------------------
# Product groups (collections & sets)
# ---------------------------------------------------------------------------


@require_GET
def group_detail(request, creator_slug, group_slug):
    """Public product group page."""
    group = get_object_or_404(
        ProductGroup.objects.select_related("creator").prefetch_related(
            "items__product__images"
        ),
        creator__slug=creator_slug,
        slug=group_slug,
        is_active=True,
    )
    _require_visible_shop(request, group.creator)
    return render(request, "commerce/group_detail.html", {"group": group})


@login_required
def create_group(request):
    """Create a product group."""
    if not hasattr(request.user, "creator_profile"):
        return redirect("creators:setup")
    profile = request.user.creator_profile

    if request.method == "POST":
        form = ProductGroupForm(request.POST, request.FILES, creator=profile)
        if form.is_valid():
            group = form.save()
            messages.success(request, f'Group "{group.title}" created. Now add products to it.')
            return redirect("commerce:edit_group", pk=group.pk)
    else:
        form = ProductGroupForm(creator=profile)

    return render(request, "commerce/group_form.html", {
        "form": form,
        "profile": profile,
    })


@login_required
def edit_group(request, pk):
    """Edit a product group."""
    if not hasattr(request.user, "creator_profile"):
        return redirect("creators:setup")
    profile = request.user.creator_profile
    group = get_object_or_404(ProductGroup, pk=pk, creator=profile)

    if request.method == "POST":
        form = ProductGroupForm(request.POST, request.FILES, instance=group, creator=profile)
        if form.is_valid():
            form.save()
            messages.success(request, f'Group "{group.title}" updated.')
            return redirect("commerce:my_products")
    else:
        form = ProductGroupForm(instance=group, creator=profile)

    return render(request, "commerce/group_form.html", {
        "form": form,
        "profile": profile,
        "group": group,
    })


@login_required
def group_items(request, pk):
    """List items in a product group (HTMX partial)."""
    if not hasattr(request.user, "creator_profile"):
        from django.http import HttpResponseForbidden
        return HttpResponseForbidden()
    group = get_object_or_404(ProductGroup, pk=pk, creator=request.user.creator_profile)
    return render(request, "commerce/_group_items.html", {
        "group": group,
        "items": group.items.select_related("product").all(),
        "available_products": request.user.creator_profile.products.exclude(
            pk__in=group.items.values_list("product_id", flat=True)
        ).order_by("title"),
    })


@login_required
@require_POST
def add_group_item(request, pk):
    """Add a product to a group via HTMX."""
    if not hasattr(request.user, "creator_profile"):
        from django.http import HttpResponseForbidden
        return HttpResponseForbidden()
    group = get_object_or_404(ProductGroup, pk=pk, creator=request.user.creator_profile)
    product_id = request.POST.get("product_id")
    if product_id:
        try:
            product_id = uuid.UUID(product_id)
        except ValueError:
            raise Http404
        product = get_object_or_404(Product, pk=product_id, creator=request.user.creator_profile)
        next_order = group.items.count()
        ProductGroupItem.objects.get_or_create(
            group=group, product=product,
            defaults={"sort_order": next_order},
        )
    return render(request, "commerce/_group_items.html", {
        "group": group,
        "items": group.items.select_related("product").all(),
        "available_products": request.user.creator_profile.products.exclude(
            pk__in=group.items.values_list("product_id", flat=True)
        ).order_by("title"),
    })


@login_required
@require_POST
def remove_group_item(request, pk, item_pk):
    """Remove a product from a group via HTMX."""
    if not hasattr(request.user, "creator_profile"):
        from django.http import HttpResponseForbidden
        return HttpResponseForbidden()
    group = get_object_or_404(ProductGroup, pk=pk, creator=request.user.creator_profile)
    item = get_object_or_404(ProductGroupItem, pk=item_pk, group=group)
    item.delete()
    return render(request, "commerce/_group_items.html", {
        "group": group,
        "items": group.items.select_related("product").all(),
        "available_products": request.user.creator_profile.products.exclude(
            pk__in=group.items.values_list("product_id", flat=True)
        ).order_by("title"),
    })


# --- Stripe Connect onboarding ---


@login_required
def connect_setup(request):
    """Pre-onboarding page — explains payments before redirecting to Stripe."""
    profile = get_object_or_404(CreatorProfile, user=request.user)
    platform_fee = settings.STRIPE_PLATFORM_FEE_PERCENT

    # Check current status if they've started onboarding
    account_status = None
    if profile.stripe_account_id:
        try:
            account_status = stripe_service.check_account_status(profile.stripe_account_id)
        except Exception:
            account_status = None

    return render(request, "commerce/connect_setup.html", {
        "profile": profile,
        "platform_fee": platform_fee,
        "account_status": account_status,
    })


@login_required
def connect_onboarding(request):
    """Start or resume Stripe Connect onboarding."""
    profile = get_object_or_404(CreatorProfile, user=request.user)

    try:
        if not profile.stripe_account_id:
            account_id = stripe_service.create_connect_account(profile)
            profile.stripe_account_id = account_id
            profile.save(update_fields=["stripe_account_id"])

        return_url = request.build_absolute_uri(reverse("commerce:connect_return"))
        refresh_url = request.build_absolute_uri(reverse("commerce:connect_setup"))

        onboarding_url = stripe_service.create_onboarding_link(
            profile.stripe_account_id, return_url, refresh_url
        )
        return redirect(onboarding_url)

    except Exception:
        logger.exception("Stripe Connect onboarding failed")
        messages.error(
            request,
            "Unable to connect to Stripe right now. Please check that Stripe is configured correctly and try again."
        )
        return redirect("commerce:connect_setup")


@login_required
def connect_return(request):
    """Return URL after Stripe Connect onboarding."""
    profile = get_object_or_404(CreatorProfile, user=request.user)

    account_status = None
    if profile.stripe_account_id:
        try:
            account_status = stripe_service.check_account_status(profile.stripe_account_id)
            if account_status["details_submitted"] and account_status["charges_enabled"]:
                profile.stripe_onboarded = True
                profile.save(update_fields=["stripe_onboarded"])
        except Exception:
            logger.exception("Failed to check Stripe account status")
            account_status = None

    return render(request, "commerce/connect_return.html", {
        "profile": profile,
        "account_status": account_status,
    })


@login_required
def stripe_dashboard(request):
    """Redirect creator to their Stripe Express dashboard."""
    profile = get_object_or_404(CreatorProfile, user=request.user)

    if not profile.stripe_account_id:
        return redirect("commerce:connect_setup")

    try:
        dashboard_url = stripe_service.create_login_link(profile.stripe_account_id)
        return redirect(dashboard_url)
    except Exception:
        logger.exception("Failed to create Stripe dashboard link")
        messages.error(request, "Unable to access the Stripe dashboard right now. Please try again.")
        return redirect("commerce:connect_setup")
