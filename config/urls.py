from django.conf import settings
from django.conf.urls.static import static
from django.contrib import admin
from django.contrib.sitemaps.views import sitemap
from django.urls import include, path
from django.views.generic import RedirectView

from wagtail import urls as wagtail_urls
from wagtail.admin import urls as wagtailadmin_urls
from wagtail.documents import urls as wagtaildocs_urls

from apps.core.manager_views import (
    cancel_invitation, invite_manager, leave_page, manager_invitation,
    manager_list, remove_manager,
)
from apps.core.friend_views import add_friend, block_member, change_friend, new_friend_link
from apps.core.views import (
    add_availability, availability_list, block_creator,
    block_venue, delete_account, delete_availability, delete_page, edit_availability,
    follow_creator, follow_venue, geocode_search, mark_all_read,
    notification_inbox, preferences, report_content, request_claim,
    request_removal, request_takedown, show_mature, submit_feedback, suspended, welcome,
)
from apps.hub.feeds import BlogFeed, UpcomingEventsFeed, events_calendar
from apps.hub.map_views import map_view
from apps.hub.plans import following, friends, member_page, my_plans
from apps.hub.sitemaps import sitemaps
from apps.hub.views import admin_dashboard, robots_txt, search
from apps.pages.views import contact, get_app, web_manifest

urlpatterns = [
    # SEO
    path("sitemap.xml", sitemap, {"sitemaps": sitemaps}, name="django.contrib.sitemaps.views.sitemap"),
    path("robots.txt", robots_txt, name="robots_txt"),
    # Feeds
    path("feeds/events/", UpcomingEventsFeed(), name="events_feed"),
    path("feeds/events.ics", events_calendar, name="events_calendar"),
    path("feeds/blog/", BlogFeed(), name="blog_feed"),
    # Admin
    path("django-admin/", admin.site.urls),
    path("dashboard/", admin_dashboard, name="admin_dashboard"),
    # Wagtail admin
    path("cms/", include(wagtailadmin_urls)),
    path("documents/", include(wagtaildocs_urls)),
    # Lets browsers install the site
    path("manifest.webmanifest", web_manifest, name="web_manifest"),
    path("app/", get_app, name="get_app"),
    # Authentication
    path("accounts/", include("allauth.urls")),
    # Addresses people guess
    path("login/", RedirectView.as_view(pattern_name="account_login", query_string=True)),
    path("signup/", RedirectView.as_view(pattern_name="account_signup", query_string=True)),
    path("register/", RedirectView.as_view(pattern_name="account_signup", query_string=True)),
    path("contact/", contact),
    # Post-signup welcome
    path("welcome/", welcome, name="welcome"),
    # Availability management (HTMX)
    path("availability/<str:profile_type>/<slug:slug>/", availability_list, name="availability_list"),

    path("claim/<str:profile_type>/<slug:slug>/", request_claim, name="request_claim"),
    path("removal/", request_takedown, name="request_takedown"),
    path("removal/<str:profile_type>/<slug:slug>/", request_removal, name="request_removal"),

    path("admin-tools/geocode-search/", geocode_search, name="geocode_search"),
    path("availability/<str:profile_type>/<slug:slug>/add/", add_availability, name="add_availability"),
    path("availability/<str:profile_type>/<slug:slug>/<uuid:pk>/edit/", edit_availability, name="edit_availability"),
    path("availability/<str:profile_type>/<slug:slug>/<uuid:pk>/delete/", delete_availability, name="delete_availability"),
    path("delete-page/<str:profile_type>/<slug:slug>/", delete_page, name="delete_page"),
    # Managers of a page, and invitations to become one
    path("managers/<str:profile_type>/<slug:slug>/", manager_list, name="manager_list"),
    path("managers/<str:profile_type>/<slug:slug>/invite/", invite_manager, name="invite_manager"),
    path("managers/<str:profile_type>/<slug:slug>/cancel/<uuid:pk>/", cancel_invitation, name="cancel_manager_invitation"),
    path("managers/<str:profile_type>/<slug:slug>/remove/<int:user_id>/", remove_manager, name="remove_manager"),
    path("managers/<str:profile_type>/<slug:slug>/leave/", leave_page, name="leave_page"),
    path("invitations/<uuid:pk>/", manager_invitation, name="manager_invitation"),
    # What a fan plans to see, and who they follow
    path("my-plans/", my_plans, name="my_plans"),
    path("my-plans/following/", following, name="following"),
    path("my-plans/friends/", friends, name="friends"),
    path("my-plans/friends/new-link/", new_friend_link, name="new_friend_link"),
    path("friends/<str:code>/", add_friend, name="add_friend"),
    path("members/<uuid:pk>/", member_page, name="member_page"),
    path("members/<uuid:pk>/friend/", change_friend, name="change_friend"),
    path("members/<uuid:pk>/block/", block_member, name="block_member"),
    # Map
    path("map/", map_view, name="map"),
    # Follow / Block / Notifications
    path("follow/creator/<slug:slug>/", follow_creator, name="follow_creator"),
    path("follow/venue/<slug:slug>/", follow_venue, name="follow_venue"),
    path("block/creator/<slug:slug>/", block_creator, name="block_creator"),
    path("block/venue/<slug:slug>/", block_venue, name="block_venue"),
    path("notifications/", notification_inbox, name="notifications"),
    path("notifications/mark-all-read/", mark_all_read, name="mark_all_read"),
    path("preferences/", preferences, name="preferences"),
    path("preferences/show-mature/", show_mature, name="show_mature"),
    path("delete-account/", delete_account, name="delete_account"),
    path("search/", search, name="search"),
    path("report/", report_content, name="report_content"),
    path("submit-feedback/", submit_feedback, name="submit_feedback"),
    path("suspended/", suspended, name="suspended"),
    # Project apps
    path("creators/", include("apps.creators.urls", namespace="creators")),
    path("venues/", include("apps.venues.urls", namespace="venues")),
    path("events/", include("apps.events.urls", namespace="events")),
]

# Optional features — gated by env-driven flags. URL include is omitted
# when disabled, so reverse() against namespaced names will fail; templates
# wrap their links in {% if FEATURE_X %} accordingly.
if settings.FEATURE_COMMERCE:
    urlpatterns.append(path("shop/", include("apps.commerce.urls", namespace="commerce")))
if settings.FEATURE_COMMUNITY:
    urlpatterns.append(path("community/", include("apps.community.urls", namespace="community")))
    urlpatterns.append(path("opportunities/", include("apps.community.opportunity_urls", namespace="opportunities")))

# Wagtail catch-all (must remain last).
urlpatterns.append(path("", include(wagtail_urls)))

if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)

    if "debug_toolbar" in settings.INSTALLED_APPS:
        import debug_toolbar

        urlpatterns = [
            path("__debug__/", include(debug_toolbar.urls)),
        ] + urlpatterns
