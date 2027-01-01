from django.contrib import admin, messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.db.models import Q
from django.shortcuts import redirect
from django.template.response import TemplateResponse
from django.urls import path
from django.utils.html import format_html
from django.utils.http import url_has_allowed_host_and_scheme
from django.utils.text import Truncator
from simple_history.admin import SimpleHistoryAdmin

from .forms import BlockedWordToolsForm
from .legal_holds import is_on_hold, place_hold, release_hold
from .models import (
    Address, AvailabilityType, BlockedWord, Feedback, FeedbackTag, LegalHold,
    ModerationEvent, Notification, ProfileAvailability, ProfileChange, Report,
    UserProfile,
)
from .notifications import (
    notify_profile_approved, notify_profile_claimed, notify_profile_returned,
    profile_type_of,
)
from .suspension import set_suspended


class ProfileAdminMixin:
    """
    What the creator and venue admins share. Publishing a waiting profile from
    its edit page tells the owner, just as the "Approve" action on the list
    does. So does giving an unclaimed profile to the person who claimed it, or
    setting a waiting profile back to draft.
    """

    @admin.action(description="Approve waiting profiles (publish)", permissions=["change"])
    def approve_profiles(self, request, queryset):
        """
        Leave alone what nobody asked to publish: drafts their owner is still
        writing, and profiles that were hidden by a removal or a suspension.
        """
        ready = list(queryset.filter(
            Q(publish_status="pending") | Q(publish_status="draft", user=None)))
        for profile in ready:
            profile.publish_status = "published"
            profile.save(update_fields=["publish_status", "updated_at"])
            notify_profile_approved(profile)
        self.message_user(
            request, f"Approved {len(ready)} waiting profile(s).",
            messages.SUCCESS if ready else messages.WARNING,
        )

    @admin.action(description="Suppress selected profiles (hide after removal request)", permissions=["change"])
    def suppress_profiles(self, request, queryset):
        profiles = list(queryset)
        for profile in profiles:
            profile.publish_status = "suppressed"
            # Keep it hidden even if the owner's suspension is lifted.
            profile.hidden_by_suspension = False
            profile.save(update_fields=["publish_status", "hidden_by_suspension", "updated_at"])
            ModerationEvent.log(
                ModerationEvent.EventType.PROFILE_SUPPRESSED,
                actor=request.user, target=f"{profile_type_of(profile)}:{profile.slug}",
            )
        self.message_user(
            request, f"Suppressed {len(profiles)} profile(s). Set back to Published to restore.")

    def save_model(self, request, obj, form, change):
        super().save_model(request, obj, form, change)
        was = form.initial.get("publish_status")
        if change and was in ("draft", "pending") and obj.publish_status == "published":
            notify_profile_approved(obj)
        elif change and was == "pending" and obj.publish_status == "draft":
            notify_profile_returned(obj)
        elif change and obj.user and obj.is_published and not form.initial.get("user"):
            notify_profile_claimed(obj)


@admin.register(Address)
class AddressAdmin(admin.ModelAdmin):
    change_form_template = "admin/core/address/change_form.html"
    list_display = ["short_display", "street", "zip_code", "has_coordinates", "coordinates_manual"]
    search_fields = ["city", "state", "street", "zip_code"]
    list_filter = ["state", "coordinates_manual"]
    fields = [
        "street", "street_2", "city", "state", "zip_code", "country",
        "latitude", "longitude", "coordinates_manual",
    ]
    actions = ["regeocode"]

    @admin.display(boolean=True, description="Geocoded")
    def has_coordinates(self, obj):
        return obj.has_coordinates

    @admin.action(description="Re-geocode selected (skips manual pins)")
    def regeocode(self, request, queryset):
        """Force a fresh lookup — useful after a geocoder change to move
        existing pins onto better coordinates. Runs inline (synchronous,
        rate-limited), so intended for small selections."""
        from apps.core.geocoding import geocode_address
        done = skipped = failed = 0
        for addr in queryset:
            if addr.coordinates_manual:
                skipped += 1
            elif geocode_address(addr):
                done += 1
            else:
                failed += 1
        self.message_user(
            request,
            f"Re-geocoded {done}; skipped {skipped} manual; {failed} unmatched.",
        )


@admin.register(UserProfile)
class UserProfileAdmin(SimpleHistoryAdmin):
    list_display = ["get_display_name", "user", "location", "is_suspended", "email_digest", "created_at"]
    search_fields = ["display_name", "user__username", "user__email", "location"]
    list_filter = ["is_suspended", "email_digest", "created_at"]
    filter_horizontal = ["followed_creators", "followed_venues"]
    readonly_fields = ["user"]
    actions = ["suspend_users", "unsuspend_users"]

    @admin.action(description="Suspend selected users and hide their content")
    def suspend_users(self, request, queryset):
        # "Select all" includes the admin, who would be locked out at once.
        queryset = queryset.exclude(user=request.user)
        updated = sum(set_suspended(p, True, request.user) for p in queryset)
        self.message_user(request, f"Suspended {updated} user(s) and hid their content.")

    @admin.action(description="Unsuspend selected users")
    def unsuspend_users(self, request, queryset):
        updated = sum(set_suspended(p, False, request.user) for p in queryset)
        self.message_user(request, f"Unsuspended {updated} user(s) and restored their content.")
        self._warn_about_holds(request, [p for p in queryset if is_on_hold(p.user)])

    def _warn_about_holds(self, request, profiles):
        if profiles:
            names = ", ".join(p.user.get_username() for p in profiles)
            self.message_user(
                request, f"Still suspended because of a legal hold: {names}. Release the hold first.",
                messages.WARNING)

    def save_model(self, request, obj, form, change):
        # The checkbox on the edit page must hide content too, like the actions.
        wanted = obj.is_suspended
        obj.is_suspended = bool(form.initial.get("is_suspended", False))
        super().save_model(request, obj, form, change)
        set_suspended(obj, wanted, request.user)
        if not wanted and is_on_hold(obj.user):
            self._warn_about_holds(request, [obj])


@admin.register(LegalHold)
class LegalHoldAdmin(admin.ModelAdmin):
    """Adding one places the hold. Deleting it releases the hold."""
    list_display = ["user", "review_on", "placed_by", "created_at"]
    search_fields = ["user__username", "user__email", "reason"]
    autocomplete_fields = ["user"]
    fields = ["user", "reason", "review_on"]

    def get_readonly_fields(self, request, obj=None):
        return ["user"] if obj else []

    def get_form(self, request, obj=None, **kwargs):
        form = super().get_form(request, obj, **kwargs)
        admin_user = request.user

        class HoldForm(form):
            def clean_user(self):
                user = self.cleaned_data["user"]
                if user == admin_user:
                    raise ValidationError("This would lock you out of your own account.")
                return user

        return HoldForm if obj is None else form

    def save_model(self, request, obj, form, change):
        if change:
            super().save_model(request, obj, form, change)
        else:
            place_hold(obj, request.user)

    def delete_model(self, request, obj):
        release_hold(obj, request.user)
        self.message_user(
            request, "Hold released. The account is still suspended, and can be deleted now.", messages.WARNING)

    def delete_queryset(self, request, queryset):
        for hold in queryset:
            self.delete_model(request, hold)


@admin.register(AvailabilityType)
class AvailabilityTypeAdmin(admin.ModelAdmin):
    list_display = ["name", "applies_to", "slug", "sort_order"]
    list_filter = ["applies_to"]
    search_fields = ["name", "slug"]
    prepopulated_fields = {"slug": ("name",)}


@admin.register(ProfileAvailability)
class ProfileAvailabilityAdmin(admin.ModelAdmin):
    list_display = ["__str__", "is_active", "note", "created_at"]
    list_filter = ["is_active", "availability_type"]
    search_fields = ["creator__display_name", "venue__name", "note"]
    autocomplete_fields = ["availability_type", "creator", "venue"]


@admin.register(Report)
class ReportAdmin(SimpleHistoryAdmin):
    list_display = ["content_type", "summary", "page_link", "reporter", "status", "created_at"]
    list_display_links = ["content_type", "summary"]
    list_filter = ["status", "content_type", "created_at"]
    list_select_related = ["reporter"]
    search_fields = ["reason", "admin_notes", "reporter__email"]
    fields = [
        "reporter", "content_type", "page_link", "content_id", "reason",
        "status", "admin_notes", "created_at", "resolved_at",
    ]
    readonly_fields = [
        "reporter", "content_type", "page_link", "content_id", "reason",
        "created_at", "resolved_at",
    ]
    actions = ["mark_reviewed", "mark_dismissed", "mark_action_taken"]

    @admin.display(description="Reason")
    def summary(self, obj):
        return Truncator(obj.reason).chars(80)

    @admin.display(description="Reported page")
    def page_link(self, obj):
        # The address came from a form, so only link to pages on this site.
        url = obj.content_url
        if url.startswith("/") and url_has_allowed_host_and_scheme(url, allowed_hosts=None):
            return format_html('<a href="{}">{}</a>', url, Truncator(url).chars(60))
        return url or "-"

    def _set_status(self, request, queryset, status):
        for report in queryset:
            report.status = status
            report.save()
        self.message_user(request, f"Updated {len(queryset)} report(s).")

    @admin.action(description="Mark as reviewed")
    def mark_reviewed(self, request, queryset):
        self._set_status(request, queryset, Report.Status.REVIEWED)

    @admin.action(description="Dismiss selected reports")
    def mark_dismissed(self, request, queryset):
        self._set_status(request, queryset, Report.Status.DISMISSED)

    @admin.action(description="Mark action taken")
    def mark_action_taken(self, request, queryset):
        self._set_status(request, queryset, Report.Status.ACTION_TAKEN)


@admin.register(FeedbackTag)
class FeedbackTagAdmin(admin.ModelAdmin):
    list_display = ["name", "show_on_form"]
    list_editable = ["show_on_form"]


@admin.register(Feedback)
class FeedbackAdmin(admin.ModelAdmin):
    list_display = ["summary", "kind", "tag_names", "page_link", "contact", "created_at", "status"]
    list_editable = ["status"]
    list_filter = ["status", "kind", "tags", "version", "created_at"]
    search_fields = ["body", "admin_notes", "page_url", "email", "reporter__email"]
    list_select_related = ["reporter"]
    fields = [
        "status", "kind", "tags", "body", "contact", "page_link",
        "browser", "window_size", "version", "created_at", "admin_notes",
    ]
    readonly_fields = ["body", "contact", "page_link", "browser", "window_size", "version", "created_at"]
    filter_horizontal = ["tags"]
    actions = ["mark_planned", "mark_done", "mark_duplicate", "mark_declined"]

    def has_add_permission(self, request):
        return False

    def get_queryset(self, request):
        return super().get_queryset(request).prefetch_related("tags")

    @admin.display(description="Feedback")
    def summary(self, obj):
        return Truncator(obj.body).chars(80)

    @admin.display(description="Tags")
    def tag_names(self, obj):
        return ", ".join(tag.name for tag in obj.tags.all())

    @admin.display(description="Page")
    def page_link(self, obj):
        if not obj.page_url:
            return "-"
        return format_html('<a href="{}">{}</a>', obj.page_url, Truncator(obj.page_url).chars(60))

    def _set_status(self, request, queryset, status):
        for feedback in queryset:
            feedback.status = status
            feedback.save()
        self.message_user(request, f"Updated {len(queryset)}.")

    @admin.action(description="Mark as planned")
    def mark_planned(self, request, queryset):
        self._set_status(request, queryset, Feedback.Status.PLANNED)

    @admin.action(description="Mark as done")
    def mark_done(self, request, queryset):
        self._set_status(request, queryset, Feedback.Status.DONE)

    @admin.action(description="Mark as duplicate")
    def mark_duplicate(self, request, queryset):
        self._set_status(request, queryset, Feedback.Status.DUPLICATE)

    @admin.action(description="Mark as not planned")
    def mark_declined(self, request, queryset):
        self._set_status(request, queryset, Feedback.Status.DECLINED)


@admin.register(ProfileChange)
class ProfileChangeAdmin(admin.ModelAdmin):
    """What changed on approved profiles, for an admin to look over."""

    list_display = ["profile_link", "details", "changed_by", "updated_at", "is_checked"]
    list_display_links = ["details"]
    list_editable = ["is_checked"]
    list_filter = ["is_checked", "updated_at"]
    list_select_related = ["creator", "venue", "changed_by"]
    search_fields = ["creator__display_name", "venue__name", "details"]
    fields = ["profile_link", "details", "changed_by", "created_at", "updated_at", "is_checked"]
    readonly_fields = ["profile_link", "details", "changed_by", "created_at", "updated_at"]
    actions = ["mark_checked"]

    def has_add_permission(self, request):
        return False

    @admin.display(description="Profile")
    def profile_link(self, obj):
        return format_html('<a href="{}">{}</a>', obj.profile.get_absolute_url(), obj.profile)

    @admin.action(description="Mark as checked")
    def mark_checked(self, request, queryset):
        self.message_user(request, f"Checked {queryset.update(is_checked=True)}.")


@admin.register(BlockedWord)
class BlockedWordAdmin(admin.ModelAdmin):
    list_display = ["word", "action", "is_active", "created_at"]
    list_editable = ["action", "is_active"]
    list_filter = ["action", "is_active"]
    search_fields = ["word"]

    def get_urls(self):
        tools = path("tools/", self.admin_site.admin_view(self.tools), name="core_blockedword_tools")
        return [tools, *super().get_urls()]

    def tools(self, request):
        """Try some text against the list, or add many words at once."""
        if not self.has_add_permission(request):
            raise PermissionDenied
        form = BlockedWordToolsForm(request.POST or None)
        results = None
        if request.method == "POST" and form.is_valid():
            if "add" in request.POST:
                added, skipped = form.add()
                self.message_user(request, f"Added {added} word(s). Skipped {skipped} already on the list.")
                return redirect("admin:core_blockedword_changelist")
            results = form.try_out()
        return TemplateResponse(request, "admin/core/blockedword/tools.html", {
            **self.admin_site.each_context(request),
            "title": "Try out or add blocked words", "opts": self.opts, "form": form, "results": results,
        })


@admin.register(Notification)
class NotificationAdmin(admin.ModelAdmin):
    list_display = ["notification_type", "recipient", "message", "is_read", "created_at"]
    list_filter = ["notification_type", "is_read", "created_at"]
    search_fields = ["message", "recipient__email"]
    readonly_fields = ["recipient", "actor", "notification_type", "message", "url", "created_at"]


@admin.register(ModerationEvent)
class ModerationEventAdmin(admin.ModelAdmin):
    """Append-only safety log (issue #93) — read-only in the admin."""
    list_display = ["created_at", "event_type", "actor", "target"]
    list_filter = ["event_type", "created_at"]
    search_fields = ["target", "detail", "actor__email"]
    readonly_fields = ["event_type", "actor", "target", "detail", "created_at"]

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
