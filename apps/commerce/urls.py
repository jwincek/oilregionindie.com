from django.urls import path

from . import views

app_name = "commerce"

# The pages for running a shop. Each one exists twice under the same name:
# without a slug for your main profile, and with one (/my-products/for/the-band/)
# for any profile you own. Link with the slug.
SHOP = [
    ("my-products/", views.my_products, "my_products"),
    ("my-products/add/", views.create_product, "create_product"),
    ("my-sales/", views.my_sales, "my_sales"),
    ("groups/add/", views.create_group, "create_group"),
    ("connect/", views.connect_setup, "connect_setup"),
    ("connect/start/", views.connect_onboarding, "connect_onboarding"),
    ("connect/return/", views.connect_return, "connect_return"),
    ("connect/dashboard/", views.stripe_dashboard, "stripe_dashboard"),
]


def _for_profile(route):
    section, rest = route.split("/", 1)
    return f"{section}/for/<slug:slug>/{rest}"


urlpatterns = [
    *[path(route, view, name=name) for route, view, name in SHOP],
    *[path(_for_profile(route), view, name=name) for route, view, name in SHOP],
    # Creator product management
    path("my-products/file/<path:name>", views.product_file, name="product_file"),
    path("my-products/<uuid:pk>/edit/", views.edit_product, name="edit_product"),
    path("my-products/<uuid:pk>/delete/", views.delete_product, name="delete_product"),
    path("my-products/<uuid:pk>/images/", views.product_images, name="product_images"),
    path("my-products/<uuid:pk>/images/add/", views.add_product_image, name="add_product_image"),
    path("my-products/<uuid:pk>/images/<int:image_pk>/delete/", views.delete_product_image, name="delete_product_image"),
    path("my-products/<uuid:pk>/mark-sold/", views.mark_sold, name="mark_sold"),
    path("my-products/<uuid:pk>/restock/", views.restock, name="restock"),
    path("my-sales/<uuid:pk>/", views.order_detail, name="order_detail"),
    path("my-sales/ship/<uuid:item_pk>/", views.mark_shipped, name="mark_shipped"),
    # Product groups
    path("groups/<uuid:pk>/edit/", views.edit_group, name="edit_group"),
    path("groups/<uuid:pk>/delete/", views.delete_group, name="delete_group"),
    path("groups/<uuid:pk>/items/", views.group_items, name="group_items"),
    path("groups/<uuid:pk>/items/add/", views.add_group_item, name="add_group_item"),
    path("groups/<uuid:pk>/items/<int:item_pk>/remove/", views.remove_group_item, name="remove_group_item"),
    # Checkout & download
    path("checkout/<uuid:product_id>/", views.create_checkout, name="create_checkout"),
    path("download/<uuid:item_pk>/", views.download, name="download"),
    path("download/t/<str:token>/", views.download_by_token, name="download_token"),
    path("checkout/success/", views.checkout_success, name="checkout_success"),
    # Stripe webhook
    path("webhooks/stripe/", views.stripe_webhook, name="stripe_webhook"),
    # Public pages (must be last — catches slugs)
    path("<slug:creator_slug>/group/<slug:group_slug>/", views.group_detail, name="group_detail"),
    path("<slug:creator_slug>/<slug:product_slug>/", views.product_detail, name="product_detail"),
]
