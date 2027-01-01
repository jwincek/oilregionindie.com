import uuid
from datetime import timedelta

from django.conf import settings
from django.db import models
from django.urls import reverse
from django.utils import timezone
from django.utils.formats import date_format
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

    def get_absolute_url(self):
        """A reply is shown on the page of the post it answers."""
        return reverse("community:detail", args=[self.parent_id or self.pk])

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


class Opportunity(models.Model):
    """A call, grant, gig, or job. People apply elsewhere, so no applications are kept."""

    class Kind(models.TextChoices):
        CALL = "call", "Call for art"
        GIG = "gig", "Gig"
        JOB = "job", "Job"
        GRANT = "grant", "Grant"
        RESIDENCY = "residency", "Residency"
        TRAINING = "training", "Training"

    class Pays(models.TextChoices):
        YES = "yes", "Yes, it pays money"
        NO = "no", "No"

    class Fee(models.TextChoices):
        NO = "no", "No, it's free"
        YES = "yes", "Yes, there's a fee"

    class Status(models.TextChoices):
        PUBLISHED = "published", "Published"
        WAITING = "waiting", "Waiting for approval"
        DECLINED = "declined", "Not approved"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    posted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="opportunities")
    kind = models.CharField(max_length=20, choices=Kind.choices)
    title = models.CharField(max_length=150)
    organization = models.CharField(max_length=150)
    area = models.CharField(max_length=100)
    description = models.TextField(max_length=5000)
    # Whether it pays and what it costs are always asked, so unpaid work and
    # pay-to-enter contests can't hide it.
    pays = models.CharField(max_length=3, choices=Pays.choices)
    pay = models.CharField(max_length=150, blank=True)
    has_fee = models.CharField(max_length=3, choices=Fee.choices)
    fee = models.CharField(max_length=150, blank=True)
    apply_url = models.URLField(max_length=500, blank=True)
    apply_email = models.EmailField(blank=True)
    deadline = models.DateField()
    closed_early = models.BooleanField(default=False)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.WAITING)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["deadline", "created_at"]
        verbose_name_plural = "opportunities"

    def __str__(self):
        return self.title

    def get_absolute_url(self):
        return reverse("opportunities:detail", args=[self.pk])

    @classmethod
    def visible(cls):
        """Those with a public page: approved, and not by suspended people."""
        return cls.objects.filter(status=cls.Status.PUBLISHED).exclude(
            posted_by__profile__is_suspended=True)

    @classmethod
    def open(cls):
        """Visible ones that still take applications, for every list."""
        return cls.visible().filter(closed_early=False, deadline__gte=timezone.localdate())

    @property
    def is_closed(self):
        return self.closed_early or self.deadline < timezone.localdate()

    @property
    def deadline_text(self):
        return date_format(self.deadline, "l, F j, Y")

    @property
    def pay_summary(self):
        if self.pays == self.Pays.YES:
            return self.pay or "Yes"
        return f"Unpaid ({self.pay})" if self.pay else "Unpaid"

    @property
    def fee_summary(self):
        return (self.fee or "There's a fee") if self.has_fee == self.Fee.YES else "Free to apply"

    @property
    def share_summary(self):
        """One line for shared links."""
        if self.is_closed:
            return f"Closed. {self.get_kind_display()} from {self.organization}"
        return (f"{self.get_kind_display()} from {self.organization}. Pay: {self.pay_summary}. "
                f"Apply by {self.deadline_text}.")
