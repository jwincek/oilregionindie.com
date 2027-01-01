from django.contrib import admin, messages

from .models import CommunityPost, Opportunity, Tag
from .opportunities import approve, decline, tell_poster


@admin.register(Tag)
class TagAdmin(admin.ModelAdmin):
    list_display = ["name", "slug"]
    prepopulated_fields = {"slug": ("name",)}


@admin.register(CommunityPost)
class CommunityPostAdmin(admin.ModelAdmin):
    list_display = ["title", "author", "post_type", "is_pinned", "created_at"]
    list_filter = ["post_type", "is_pinned", "created_at"]
    search_fields = ["title", "body"]


@admin.register(Opportunity)
class OpportunityAdmin(admin.ModelAdmin):
    list_display = ["title", "kind", "organization", "posted_by", "deadline", "status"]
    list_filter = ["status", "kind", "pays", "has_fee", "deadline"]
    search_fields = ["title", "organization", "description"]
    raw_id_fields = ["posted_by"]
    actions = ["approve_waiting", "decline_waiting"]

    def save_model(self, request, obj, form, change):
        super().save_model(request, obj, form, change)
        if change and "status" in form.changed_data and obj.status != Opportunity.Status.WAITING:
            tell_poster(obj)

    @admin.action(description="Approve opportunities that are waiting", permissions=["change"])
    def approve_waiting(self, request, queryset):
        self._answer(request, queryset, approve, "approved")

    @admin.action(description="Turn down opportunities that are waiting", permissions=["change"])
    def decline_waiting(self, request, queryset):
        self._answer(request, queryset, decline, "turned down")

    def _answer(self, request, queryset, act, done):
        waiting = list(queryset.filter(status=Opportunity.Status.WAITING))
        for opportunity in waiting:
            act(opportunity)
        self.message_user(
            request, f"{len(waiting)} opportunities {done}.",
            messages.SUCCESS if waiting else messages.WARNING,
        )
