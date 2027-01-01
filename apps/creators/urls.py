from django.urls import path

from . import views

app_name = "creators"

# The pages for editing a profile. Each one exists twice under the same name:
# without a slug for your own profile (/creators/edit/), and with one for any
# profile you own or manage (/creators/the-band/edit/). Link with the slug.
EDITING = [
    ("edit/", views.edit, "edit"),
    ("submit-for-review/", views.submit_for_review, "submit_for_review"),
    ("stats/", views.stats, "stats"),
    # Media (HTMX)
    ("media/", views.media_items, "media_items"),
    ("media/add/", views.add_media, "add_media"),
    ("media/preview/", views.preview_embed, "preview_embed"),
    ("media/bulk-upload/", views.bulk_upload_media, "bulk_upload_media"),
    ("media/<uuid:pk>/edit/", views.edit_media, "edit_media"),
    ("media/<uuid:pk>/delete/", views.delete_media, "delete_media"),
    # Social links (HTMX)
    ("social-links/", views.social_links, "social_links"),
    ("social-links/add/", views.add_social_link, "add_social_link"),
    ("social-links/<int:pk>/edit/", views.edit_social_link, "edit_social_link"),
    ("social-links/<int:pk>/delete/", views.delete_social_link, "delete_social_link"),
]

urlpatterns = [
    path("", views.directory, name="directory"),
    path("setup/", views.setup, name="setup"),
    *[path(route, view, name=name) for route, view, name in EDITING],
    *[path(f"<slug:slug>/{route}", view, name=name) for route, view, name in EDITING],
    # Profile events (HTMX)
    path("<slug:slug>/events/", views.profile_events, name="profile_events"),
    # Detail (must be last — catches slugs)
    path("<slug:slug>/", views.detail, name="detail"),
]
