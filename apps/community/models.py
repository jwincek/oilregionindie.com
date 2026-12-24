import uuid
from datetime import timedelta

from django.conf import settings
from django.db import models
from wagtail.search import index

from apps.core.models import UserProfile
from apps.core.slugs import unique_slug


class Tag(models.Model):
    """Community post tag."""

    name = models.CharField(max_length=100, unique=True)
    slug = models.SlugField(unique=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name

    def save(self, *args, **kwargs):
        if not self.slug:
            self.slug = unique_slug(self, self.name, Tag.objects.all(), fallback="tag")
        super().save(*args, **kwargs)


class CommunityPost(index.Indexed, models.Model):
    """
    Community discussion posts.
    Uses plain TextField (not Wagtail RichTextField) since these are
    rendered through Django views, not Wagtail pages.
    """

    class PostType(models.TextChoices):
        DISCUSSION = "discussion", "Discussion"
        ANNOUNCEMENT = "announcement", "Announcement"
        OPPORTUNITY = "opportunity", "Opportunity"
        REVIEW = "review", "Review"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    author = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="community_posts",
    )
    title = models.CharField(max_length=255, blank=True)
    body = models.TextField()
    post_type = models.CharField(
        max_length=20, choices=PostType.choices, default=PostType.DISCUSSION
    )
    tags = models.ManyToManyField(Tag, blank=True, related_name="posts")
    liked_by = models.ManyToManyField(
        settings.AUTH_USER_MODEL, blank=True, related_name="liked_posts",
    )
    is_pinned = models.BooleanField(default=False)

    # Threaded replies
    parent = models.ForeignKey(
        "self", on_delete=models.CASCADE, null=True, blank=True, related_name="replies"
    )

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    search_fields = [
        index.SearchField("title", boost=10),
        index.SearchField("body"),
        index.FilterField("parent_id"),
        index.FilterField("author_id"),
    ]

    class Meta:
        ordering = ["-is_pinned", "-created_at"]

    @classmethod
    def get_indexed_objects(cls):
        # Replies have no page of their own, so search doesn't list them.
        return super().get_indexed_objects().filter(parent__isnull=True)

    @classmethod
    def visible(cls):
        """Posts and replies to show publicly: not those by suspended people."""
        # By author_id, because the search index can only filter on that.
        return cls.objects.exclude(
            author_id__in=UserProfile.objects.filter(is_suspended=True).values("user_id"))

    def __str__(self):
        return self.title or f"Post by {self.author}"

    @property
    def was_edited(self):
        # Both times are set separately on the first save, a moment apart.
        return self.updated_at - self.created_at > timedelta(seconds=5)
