import decimal
import uuid
from datetime import timedelta

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.utils import timezone
from simple_history.models import HistoricalRecords
from wagtail.contrib.settings.models import BaseGenericSetting, register_setting

from . import word_filter
from .slugs import unique_slug


# ---------------------------------------------------------------------------
# Shared choices
# ---------------------------------------------------------------------------


class SocialPlatform(models.TextChoices):
    """Platform choices shared by creator and venue social links."""
    INSTAGRAM = "instagram", "Instagram"
    BANDCAMP = "bandcamp", "Bandcamp"
    SOUNDCLOUD = "soundcloud", "SoundCloud"
    SPOTIFY = "spotify", "Spotify"
    YOUTUBE = "youtube", "YouTube"
    FACEBOOK = "facebook", "Facebook"
    TIKTOK = "tiktok", "TikTok"
    MASTODON = "mastodon", "Mastodon"
    BLUESKY = "bluesky", "Bluesky"
    ETSY = "etsy", "Etsy"
    THREADS = "threads", "Threads"
    TWITTER_X = "twitter_x", "X / Twitter"
    LINKEDIN = "linkedin", "LinkedIn"
    GOOGLE_BUSINESS = "google_business", "Google Business"
    OTHER = "other", "Other"


# ---------------------------------------------------------------------------
# Address model (concrete, shared via ForeignKey)
# ---------------------------------------------------------------------------


class Address(models.Model):
    """
    A reusable, geocodable address. Linked from VenueProfile (required)
    and optionally from CreatorProfile and UserProfile for location-based
    discovery. Centralizes geocoding and distance queries in one place.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    street = models.TextField(blank=True, help_text="Street address / line 1")
    street_2 = models.CharField(max_length=255, blank=True, help_text="Apt, suite, unit, etc.")
    city = models.CharField(max_length=100)
    state = models.CharField(max_length=50)
    zip_code = models.CharField(max_length=20, blank=True)
    country = models.CharField(max_length=100, default="US")
    latitude = models.DecimalField(max_digits=9, decimal_places=6, null=True, blank=True)
    longitude = models.DecimalField(max_digits=9, decimal_places=6, null=True, blank=True)
    coordinates_manual = models.BooleanField(
        default=False,
        help_text="Coordinates placed by hand — auto-geocoding and the "
                  "clear-on-edit rule both leave them alone.",
    )

    class Meta:
        ordering = ["state", "city"]
        verbose_name_plural = "Addresses"

    def __str__(self):
        return self.short_display

    @property
    def short_display(self):
        """City, State format for compact display."""
        parts = [self.city, self.state]
        return ", ".join(p for p in parts if p)

    @property
    def full_display(self):
        """Full address for detail views."""
        parts = [self.street, self.street_2, self.city, self.state, self.zip_code]
        return ", ".join(p for p in parts if p)

    @property
    def has_coordinates(self):
        return self.latitude is not None and self.longitude is not None

    @property
    def directions_url(self):
        """Google Maps directions link. Prefers the stored coordinates so
        it honors a manually-placed pin and lands on the real building,
        rather than handing Google the address text to re-geocode (which
        can reintroduce the small-town interpolation error we correct for).
        Falls back to the address text only when there are no coordinates.
        """
        if self.has_coordinates:
            dest = f"{self.latitude},{self.longitude}"
        elif self.full_display:
            from urllib.parse import quote_plus
            dest = quote_plus(self.full_display)
        else:
            return ""
        return f"https://www.google.com/maps/dir/?api=1&destination={dest}"

    _LOCATION_FIELDS = ["street", "street_2", "city", "state", "zip_code", "country"]

    @staticmethod
    def _as_decimal(value):
        """Normalize for comparison: a bare Python float compared against
        a Decimal fetched from the DB is almost never == due to binary
        floating-point imprecision (Decimal('41.4352') != 41.4352), even
        when both describe the same coordinate. Route through str() first.
        """
        if value is None or isinstance(value, decimal.Decimal):
            return value
        return decimal.Decimal(str(value))

    def save(self, *args, **kwargs):
        # If the place text changed but the coordinates weren't updated in
        # this same save, the old coordinates describe somewhere else now
        # and must not survive — geocode_all_pending() only ever re-geocodes
        # rows where latitude IS NULL, so a stale value here would silently
        # point at the wrong location forever. Clearing puts it back in the
        # geocoding queue instead. Manually-placed pins are exempt: a human
        # corrected the geocoder deliberately, so a later text tweak must not
        # wipe their work.
        if self.pk and not self.coordinates_manual:
            previous = Address.objects.filter(pk=self.pk).values(
                *self._LOCATION_FIELDS, "latitude", "longitude"
            ).first()
            if previous:
                location_changed = any(
                    getattr(self, f) != previous[f] for f in self._LOCATION_FIELDS
                )
                coords_untouched = (
                    self._as_decimal(self.latitude) == self._as_decimal(previous["latitude"])
                    and self._as_decimal(self.longitude) == self._as_decimal(previous["longitude"])
                )
                if location_changed and coords_untouched:
                    self.latitude = None
                    self.longitude = None
                    # A caller that restricted update_fields to the text
                    # columns would otherwise never persist the clear.
                    update_fields = kwargs.get("update_fields")
                    if update_fields is not None:
                        kwargs["update_fields"] = set(update_fields) | {
                            "latitude", "longitude",
                        }
        super().save(*args, **kwargs)


# ---------------------------------------------------------------------------
# Abstract base for publishable profiles (Creator, Venue)
# ---------------------------------------------------------------------------


class PublishableProfile(models.Model):
    """
    Abstract base model for Creator and Venue profiles.
    Provides common fields: identity, images, publishing, Stripe,
    manager permissions, timestamps, and slug generation.
    """

    # Slugs a profile can't have, because the address is one of our own pages.
    RESERVED_SLUGS = frozenset()

    class PublishStatus(models.TextChoices):
        DRAFT = "draft", "Draft"
        PENDING = "pending", "Pending Review"
        PUBLISHED = "published", "Published"
        # Hidden after a removal request from a non-consenting subject
        # (issue #90). Excluded everywhere by the publish_status="published"
        # filters, so it disappears from public views without query changes.
        # Reversible — set back to Published to restore.
        SUPPRESSED = "suppressed", "Suppressed"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    slug = models.SlugField(max_length=255, unique=True)
    website = models.URLField(blank=True)
    profile_image = models.ImageField(upload_to="profiles/%(class)s/", blank=True)
    header_image = models.ImageField(upload_to="headers/%(class)s/", blank=True)
    publish_status = models.CharField(
        max_length=20,
        choices=PublishStatus.choices,
        default=PublishStatus.DRAFT,
        help_text="Draft → Pending Review → Published",
    )
    submitted_at = models.DateTimeField(
        null=True, blank=True,
        help_text="When the profile was submitted for review",
    )
    # Tells a profile hidden by its owner's suspension from one an admin hid.
    hidden_by_suspension = models.BooleanField(default=False, editable=False)

    # Stripe Connect
    stripe_account_id = models.CharField(max_length=255, blank=True)
    stripe_onboarded = models.BooleanField(default=False)

    # For unclaimed (admin-seeded) profiles: a known contact address that
    # helps verify the eventual claimant. Never displayed publicly.
    claim_contact_email = models.EmailField(
        blank=True,
        help_text="Contact for verifying a claim on this profile (not shown publicly)",
    )

    # Timestamps
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        abstract = True

    @property
    def is_published(self):
        """Backward-compatible property for views and templates."""
        return self.publish_status == self.PublishStatus.PUBLISHED

    @property
    def is_pending(self):
        return self.publish_status == self.PublishStatus.PENDING

    @property
    def is_draft(self):
        return self.publish_status == self.PublishStatus.DRAFT

    @property
    def is_suppressed(self):
        return self.publish_status == self.PublishStatus.SUPPRESSED

    def generate_unique_slug(self, source_text):
        """Generate a unique slug from source text, appending numbers if needed."""
        return unique_slug(
            self, source_text, self.__class__.objects.all(),
            fallback="profile", reserved=self.RESERVED_SLUGS,
        )

    def save(self, *args, **kwargs):
        # Optimize images on upload
        from .image_utils import optimize_image, MAX_PROFILE_SIZE, MAX_HEADER_SIZE
        if self.profile_image:
            optimize_image(self.profile_image, MAX_PROFILE_SIZE)
        if self.header_image:
            optimize_image(self.header_image, MAX_HEADER_SIZE)
        super().save(*args, **kwargs)

    def public_links(self):
        """Every outside link on the public page, labelled. For profile_changes.py."""
        links = [f"Website: {self.website}"] if self.website else []
        return links + [
            f"{link.get_platform_display()}: {link.url}" for link in self.social_links.all()
        ]

    @property
    def active_availabilities(self):
        """Active availability flags, using prefetched ones on lists of profiles."""
        flags = self.availabilities.all()
        if "availabilities" not in getattr(self, "_prefetched_objects_cache", {}):
            flags = flags.select_related("availability_type")
        return sorted(
            (flag for flag in flags if flag.is_active),
            key=lambda flag: flag.availability_type.sort_order,
        )

    @property
    def can_accept_payments(self):
        return bool(self.stripe_account_id and self.stripe_onboarded)

    @property
    def is_claimed(self):
        return self.user_id is not None

    def can_be_edited_by(self, user):
        """
        Check if a user has permission to edit this profile.
        Requires child models to define `user` and `managers` fields.
        """
        if not user or not user.is_authenticated:
            return False
        if user == self.user:  # can't sign in while on legal hold
            return True
        return (
            self.managers.filter(pk=user.pk).exists()
            and not LegalHold.objects.filter(user_id=self.user_id).exists()
        )

    def profile_in_the_way(self, user):
        """The profile that stops this user from owning this one, or None."""
        return None

    @classmethod
    def run_by(cls, user):
        """Every profile of this kind that the user owns or manages."""
        # Subqueries rather than joins, so that no profile comes back twice.
        return cls.objects.filter(
            models.Q(user=user) | models.Q(pk__in=cls.managers.through.objects.filter(
                user=user).values(cls._meta.model_name))
        )


# ---------------------------------------------------------------------------
# UserProfile (for fans / community members)
# ---------------------------------------------------------------------------


class UserProfile(models.Model):
    """
    Lightweight profile for all users — fans, community members, and
    creators/venue owners alike. Auto-created on registration via signal.
    Provides community identity and follows without requiring a
    CreatorProfile or VenueProfile.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="profile",
    )
    display_name = models.CharField(
        max_length=255, blank=True,
        help_text="Public name; the username is shown if blank",
    )
    avatar = models.ImageField(upload_to="avatars/", blank=True)
    bio = models.TextField(blank=True, max_length=500)
    location = models.CharField(max_length=255, blank=True, help_text="City or region")
    address = models.ForeignKey(
        Address,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="user_profiles",
        help_text="Optional structured address for location-based features",
    )

    # Follows
    followed_creators = models.ManyToManyField(
        "creators.CreatorProfile", blank=True, related_name="followers"
    )
    followed_venues = models.ManyToManyField(
        "venues.VenueProfile", blank=True, related_name="followers"
    )

    # Blocking (issue #89): self-service safety. A block severs contact in
    # both directions — see apps.core.blocks.is_blocked_between.
    blocked_users = models.ManyToManyField(
        settings.AUTH_USER_MODEL, blank=True, related_name="blocked_by",
    )

    # Moderation
    is_suspended = models.BooleanField(
        default=False,
        help_text="Suspended users cannot log in, and their profiles, events, and "
                  "posts are hidden",
    )

    # Preferences
    email_digest = models.BooleanField(
        default=True,
        help_text="Receive email updates about followed creators and events",
    )
    event_reminders = models.BooleanField(
        default=True,
        help_text="Get an email and a notification the day before an event they answered",
    )
    new_event_notices = models.BooleanField(
        default=True,
        help_text="Get a notification when a page they follow has a new event",
    )
    shows_mature = models.BooleanField(
        "shows mature work", default=False,
        help_text="They said they're 18 or older and chose to see work marked Mature",
    )

    has_fan_page = models.BooleanField(
        default=False,
        help_text="Signed-in members can see their page and ask to be friends",
    )
    shares_plans = models.BooleanField(
        default=True,
        help_text="Friends can see the events they're going to",
    )
    friend_code = models.CharField(max_length=32, unique=True, null=True, editable=False)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    history = HistoricalRecords(
        # What someone chooses to look at isn't worth keeping a record of, and
        # an old friend link must not outlive a new one.
        excluded_fields=["updated_at", "shows_mature", "friend_code"],
        m2m_fields=[],  # follows are noisy and not security-sensitive
    )

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return self.get_display_name()

    def get_display_name(self):
        """
        The name other people see. Never the email address, or any part of it:
        this appears on public pages.
        """
        # A username may itself be an email address, so stop at the "@".
        return (
            self.display_name
            or self.user.get_full_name()
            or self.user.get_username().split("@")[0]
            or f"User {self.user.pk}"
        )

    def has_blocked(self, user):
        """True if this profile's owner has blocked the given user."""
        return bool(user) and self.blocked_users.filter(pk=user.pk).exists()


class Friendship(models.Model):
    """
    Two members who agreed to be friends, or one asking the other. Use the
    functions in friends.py, which know who may ask and who may see what.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    from_user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="friendships_sent")
    to_user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="friendships_received")
    accepted_at = models.DateTimeField(null=True, blank=True)
    # Kept so that the same person can't ask again and again. They aren't told.
    declined_at = models.DateTimeField(null=True, blank=True)
    # The sender took back a request that had been declined. Deleting it would
    # let them ask again, and refusing to would give the answer away.
    taken_back = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        constraints = [
            models.UniqueConstraint(fields=["from_user", "to_user"], name="one_friendship_each_way"),
            models.CheckConstraint(
                condition=~models.Q(from_user=models.F("to_user")), name="not_friends_with_yourself"),
        ]

    def __str__(self):
        return f"{self.from_user} and {self.to_user}"


# ---------------------------------------------------------------------------
# Notifications
# ---------------------------------------------------------------------------


class Notification(models.Model):
    """In-app notification for follows, likes, bookings, etc."""

    class NotificationType(models.TextChoices):
        FOLLOW = "follow", "New Follower"
        LIKE = "like", "Post Liked"
        REPLY = "reply", "New Reply"
        BOOKING = "booking", "Booking Update"
        PROFILE_APPROVED = "profile_approved", "Profile Update"
        EVENT = "event", "Event Update"
        NEW_EVENT = "new_event", "New Event"
        REMINDER = "reminder", "Reminder"
        FRIEND = "friend", "Friends"
        SALE = "sale", "New Sale"
        OPPORTUNITY = "opportunity", "Opportunity Update"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    recipient = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="notifications",
    )
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="actions",
        null=True, blank=True,
    )
    notification_type = models.CharField(
        max_length=20, choices=NotificationType.choices,
    )
    message = models.CharField(max_length=500)
    url = models.CharField(max_length=500, blank=True)
    is_read = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.notification_type}: {self.message}"


# ---------------------------------------------------------------------------
# Content reports
# ---------------------------------------------------------------------------


class Report(models.Model):
    """User-submitted report of problematic content or behavior."""

    class ContentType(models.TextChoices):
        PROFILE = "profile", "Profile"
        POST = "post", "Community Post"
        ENDORSEMENT = "endorsement", "Endorsement"
        USER = "user", "User"
        EVENT = "event", "Event"
        REPLY = "reply", "Community Reply"
        PRODUCT = "product", "Product"
        OPPORTUNITY = "opportunity", "Opportunity"
        MEDIA = "media", "Creator's work"
        REMOVAL = "removal", "Removal request"

    class Status(models.TextChoices):
        PENDING = "pending", "Pending Review"
        REVIEWED = "reviewed", "Reviewed"
        DISMISSED = "dismissed", "Dismissed"
        ACTION_TAKEN = "action_taken", "Action Taken"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    reporter = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        related_name="reports_filed",
        null=True,
        blank=True,
        help_text="Null for anonymous removal requests; also "
                  "null after the reporter deletes their account.",
    )
    content_type = models.CharField(max_length=20, choices=ContentType.choices)
    content_id = models.CharField(
        max_length=255,
        help_text="UUID or identifier of the reported content",
    )
    content_url = models.CharField(max_length=500, blank=True)
    reason = models.TextField(help_text="Why is this being reported?")
    status = models.CharField(
        max_length=20, choices=Status.choices, default=Status.PENDING,
    )
    admin_notes = models.TextField(blank=True, help_text="Internal notes (not shown to reporter)")
    created_at = models.DateTimeField(auto_now_add=True)
    resolved_at = models.DateTimeField(null=True, blank=True)

    history = HistoricalRecords()

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"Report: {self.content_type} by {self.reporter}"

    def save(self, *args, **kwargs):
        # prune_old_data deletes resolved reports, counting from resolved_at.
        if self.status == self.Status.PENDING:
            self.resolved_at = None
        elif self.resolved_at is None:
            self.resolved_at = timezone.now()
        super().save(*args, **kwargs)


class FeedbackTag(models.Model):
    """A topic for sorting feedback, such as "Events"."""

    name = models.CharField(max_length=40, unique=True)
    show_on_form = models.BooleanField(
        default=True,
        help_text="Let people choose this tag when they send feedback. "
                  "Turn off for tags only admins use.",
    )

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name


class Feedback(models.Model):
    """
    What someone thinks of the site itself. Problems with people or their
    posts are Reports.
    """

    class Kind(models.TextChoices):
        BUG = "bug", "Something's broken"
        CONFUSING = "confusing", "Something's confusing"
        IDEA = "feature", "An idea"
        GENERAL = "general", "Something else"

    class Status(models.TextChoices):
        NEW = "new", "New"
        PLANNED = "planned", "Planned"
        DONE = "done", "Done"
        DUPLICATE = "duplicate", "Duplicate"
        DECLINED = "declined", "Not planned"

    OPEN_STATUSES = (Status.NEW, Status.PLANNED)

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    reporter = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        related_name="feedback_sent",
        null=True,
        blank=True,
        help_text="Empty if they weren't signed in, or have deleted their account.",
    )
    email = models.EmailField(blank=True, help_text="Only if they weren't signed in and gave one")
    kind = models.CharField(max_length=20, choices=Kind.choices, default=Kind.GENERAL)
    body = models.TextField(max_length=5000)
    tags = models.ManyToManyField(FeedbackTag, blank=True, related_name="feedback")

    page_url = models.CharField("page", max_length=500, blank=True)
    browser = models.CharField(max_length=300, blank=True)
    window_size = models.CharField(max_length=20, blank=True)
    version = models.CharField(max_length=50, blank=True)

    status = models.CharField(max_length=20, choices=Status.choices, default=Status.NEW)
    admin_notes = models.TextField(blank=True, help_text="Not shown to the person who wrote in")
    created_at = models.DateTimeField(auto_now_add=True)
    closed_at = models.DateTimeField(null=True, blank=True, editable=False)

    class Meta:
        ordering = ["-created_at"]
        verbose_name_plural = "feedback"

    def __str__(self):
        return f"{self.get_kind_display()}: {self.body[:50]}"

    def save(self, *args, **kwargs):
        # prune_old_data deletes closed feedback, counting from closed_at.
        if self.status in self.OPEN_STATUSES:
            self.closed_at = None
        elif self.closed_at is None:
            self.closed_at = timezone.now()
        super().save(*args, **kwargs)

    @property
    def contact(self):
        return self.reporter.email if self.reporter else self.email


class ModerationEvent(models.Model):
    """
    Append-only log of safety-relevant actions (issue #93): reports, blocks,
    removal requests, suppressions, suspensions.

    This is the DURABLE tier of the tiered-retention model — never pruned —
    so routine change-history (simple_history) can age out on a short window
    while the accountability record persists. Evidence is snapshotted here at
    the moment of the action rather than reconstructed from mutable history.

    ``actor`` is SET_NULL and ``target`` is free text (not a FK) on purpose:
    the record must survive deletion of either party, so an account can't
    erase the log of what it did (or of what was done about it).
    """

    class EventType(models.TextChoices):
        REPORT_FILED = "report_filed", "Report filed"
        REMOVAL_REQUESTED = "removal_requested", "Removal requested"
        USER_BLOCKED = "user_blocked", "User blocked"
        USER_UNBLOCKED = "user_unblocked", "User unblocked"
        PROFILE_SUPPRESSED = "profile_suppressed", "Profile suppressed"
        ACCOUNT_SUSPENDED = "account_suspended", "Account suspended"
        ACCOUNT_RESTORED = "account_restored", "Suspension lifted"
        HOLD_PLACED = "hold_placed", "Legal hold placed"
        HOLD_RELEASED = "hold_released", "Legal hold released"
        FILE_SECURED = "file_secured", "File moved to private storage"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    event_type = models.CharField(max_length=32, choices=EventType.choices)
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True, blank=True,
        related_name="moderation_actions",
        help_text="Who took the action; null for anonymous or system.",
    )
    target = models.CharField(
        max_length=255, blank=True,
        help_text="Human-readable subject (profile slug, username, content id).",
    )
    detail = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.get_event_type_display()} — {self.target} ({self.created_at:%Y-%m-%d})"

    @classmethod
    def log(cls, event_type, actor=None, target="", detail=""):
        """Record a safety event. Safe to call with an AnonymousUser."""
        actor_obj = actor if getattr(actor, "is_authenticated", False) else None
        return cls.objects.create(
            event_type=event_type, actor=actor_obj,
            target=str(target)[:255], detail=detail,
        )


# ---------------------------------------------------------------------------
# Legal holds
# ---------------------------------------------------------------------------


def _a_year_from_now():
    return timezone.localdate() + timedelta(days=365)


class LegalHold(models.Model):
    """
    An account whose content must be kept, for the police or a court. It exists
    for as long as the hold does. Use place_hold() and release_hold() in
    apps/core/legal_holds.py, which also suspend the account and keep a record.
    """

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,  # so nothing can delete the account
        related_name="legal_hold",
        help_text="They won't be able to sign in, and what they posted will be hidden.",
    )
    reason = models.TextField(
        help_text="Such as a report number, or who asked and when. Don't describe or paste the content.",
    )
    review_on = models.DateField(
        "review on", default=_a_year_from_now,
        help_text="From this day, the admins get a weekly email until the hold is released or the date is changed.",
    )
    placed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
        null=True, blank=True, editable=False, related_name="legal_holds_placed",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["review_on"]

    def __str__(self):
        return f"Legal hold on {self.user.get_username()}"


# ---------------------------------------------------------------------------
# Word filter
# ---------------------------------------------------------------------------


class BlockedWord(models.Model):
    """A word or phrase that members can't post, or that the admins want to check."""

    class Action(models.TextChoices):
        REFUSE = "refuse", "Refuse it"
        REVIEW = "review", "Allow it, and tell the admins"

    word = models.CharField(
        max_length=100, unique=True,
        help_text="Plurals, stretched letters, and look-alike characters are found too.",
    )
    action = models.CharField(
        "when somebody writes it", max_length=10, choices=Action.choices, default=Action.REFUSE,
        help_text="Private booking messages are never sent to the admins.",
    )
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["word"]

    def __str__(self):
        return self.word

    def clean(self):
        if self.word and not word_filter.usable(self.word):
            raise ValidationError({"word": "Use at least two letters or numbers."})

    @classmethod
    def active(cls):
        return list(cls.objects.filter(is_active=True))

    @classmethod
    def find_in(cls, text, words=None):
        """[(word, the matching part of the text)]. Pass ``words`` to check several texts."""
        if not text:
            return []
        text = word_filter.simplify(text)
        found = ((word, word_filter.find(text, word.word)) for word in (cls.active() if words is None else words))
        return [(word, part) for word, part in found if part]

    @classmethod
    def check_content(cls, text):
        """The words found in ``text``, whatever should happen to them."""
        return [word.word for word, part in cls.find_in(text)]

    @classmethod
    def refuse(cls, found):
        """Raise a form error that names the refused words, if there are any."""
        parts = dict.fromkeys(part for word, part in found if word.action == cls.Action.REFUSE)
        if parts:
            named = ", ".join(f'"{part}"' for part in parts)
            raise ValidationError(
                f"This field contains content that isn't allowed: {named}. "
                "Please review our Code of Conduct.")


# ---------------------------------------------------------------------------
# Availability (shared across Creator and Venue profiles)
# ---------------------------------------------------------------------------


class ProfileView(models.Model):
    """
    Daily view count for a profile. One row per profile per day.
    Keeps the table small while providing useful analytics.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    creator = models.ForeignKey(
        "creators.CreatorProfile",
        on_delete=models.CASCADE,
        null=True, blank=True,
        related_name="view_counts",
    )
    venue = models.ForeignKey(
        "venues.VenueProfile",
        on_delete=models.CASCADE,
        null=True, blank=True,
        related_name="view_counts",
    )
    date = models.DateField()
    count = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ["-date"]
        constraints = [
            models.UniqueConstraint(
                fields=["creator", "date"],
                condition=models.Q(creator__isnull=False),
                name="unique_creator_view_per_day",
            ),
            models.UniqueConstraint(
                fields=["venue", "date"],
                condition=models.Q(venue__isnull=False),
                name="unique_venue_view_per_day",
            ),
        ]

    def __str__(self):
        profile = self.creator or self.venue
        return f"{profile} — {self.date}: {self.count} views"

    @classmethod
    def record_view(cls, creator=None, venue=None):
        """Increment today's view count for a profile."""
        from django.utils import timezone
        today = timezone.localdate()
        if creator:
            obj, _ = cls.objects.get_or_create(creator=creator, date=today)
        elif venue:
            obj, _ = cls.objects.get_or_create(venue=venue, date=today)
        else:
            return
        cls.objects.filter(pk=obj.pk).update(count=models.F("count") + 1)


class AvailabilityType(models.Model):
    """
    A type of availability signal: "Available for Booking", "Accepting
    Commissions", "Gallery Space Available", etc. Seeded via seed_data,
    new types can be added without migrations.
    """

    class AppliesTo(models.TextChoices):
        CREATOR = "creator", "Creator"
        VENUE = "venue", "Venue"
        BOTH = "both", "Both"

    name = models.CharField(max_length=100, unique=True)
    slug = models.SlugField(unique=True)
    applies_to = models.CharField(
        max_length=10,
        choices=AppliesTo.choices,
        default=AppliesTo.BOTH,
        help_text="Which profile types can use this availability flag",
    )
    description = models.TextField(
        blank=True,
        help_text="Shown to users when selecting this availability type",
    )
    icon = models.CharField(max_length=50, blank=True)
    sort_order = models.IntegerField(default=0)

    class Meta:
        ordering = ["sort_order", "name"]
        verbose_name = "Availability Type"
        verbose_name_plural = "Availability Types"

    def __str__(self):
        return self.name

    def save(self, *args, **kwargs):
        if not self.slug:
            self.slug = unique_slug(
                self, self.name, AvailabilityType.objects.all(), fallback="availability",
            )
        super().save(*args, **kwargs)

    @classmethod
    def turn_on(cls, slug, profile):
        """Set this availability on a profile, if the hub offers it."""
        found = cls.objects.filter(slug=slug).first()
        if found:
            profile.availabilities.get_or_create(availability_type=found)

    @classmethod
    def for_creators(cls):
        return cls.objects.filter(applies_to__in=[cls.AppliesTo.CREATOR, cls.AppliesTo.BOTH])

    @classmethod
    def for_venues(cls):
        return cls.objects.filter(applies_to__in=[cls.AppliesTo.VENUE, cls.AppliesTo.BOTH])


class ProfileAvailability(models.Model):
    """
    A specific availability signal set by a creator or venue.
    e.g., "Alice is Available for Booking" with a note "Weekends only, July–September".
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    availability_type = models.ForeignKey(
        AvailabilityType,
        on_delete=models.CASCADE,
        related_name="profile_availabilities",
    )

    # One of these will be set, not both
    creator = models.ForeignKey(
        "creators.CreatorProfile",
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="availabilities",
    )
    venue = models.ForeignKey(
        "venues.VenueProfile",
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="availabilities",
    )

    is_active = models.BooleanField(
        default=True,
        help_text="Toggle off to pause without deleting",
    )
    note = models.CharField(
        max_length=255,
        blank=True,
        help_text='e.g., "Weekends only", "Booked through June, open July onward"',
    )

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["availability_type__sort_order"]
        verbose_name = "Profile Availability"
        verbose_name_plural = "Profile Availabilities"
        constraints = [
            models.UniqueConstraint(
                fields=["availability_type", "creator"],
                condition=models.Q(creator__isnull=False),
                name="unique_availability_per_creator",
            ),
            models.UniqueConstraint(
                fields=["availability_type", "venue"],
                condition=models.Q(venue__isnull=False),
                name="unique_availability_per_venue",
            ),
        ]

    def __str__(self):
        profile = self.creator or self.venue
        status = "Active" if self.is_active else "Paused"
        return f"{profile} — {self.availability_type.name} [{status}]"

    @property
    def profile(self):
        """Return whichever profile this availability belongs to."""
        return self.creator or self.venue


# ---------------------------------------------------------------------------
# Invitations to help manage a page
# ---------------------------------------------------------------------------


class ManagerInvitation(models.Model):
    """
    An owner's offer to let somebody help manage a page. It is addressed to an
    email, so sending one never tells the owner whether that person has an
    account. Accepting deletes it. The rules are in manager_invitations.py.
    """

    LIFETIME_DAYS = 30

    class Status(models.TextChoices):
        PENDING = "pending", "Waiting for an answer"
        # Kept until it expires, so the owner can't keep asking.
        DECLINED = "declined", "Declined"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    creator = models.ForeignKey(
        "creators.CreatorProfile",
        on_delete=models.CASCADE,
        null=True, blank=True,
        related_name="manager_invitations",
    )
    venue = models.ForeignKey(
        "venues.VenueProfile",
        on_delete=models.CASCADE,
        null=True, blank=True,
        related_name="manager_invitations",
    )
    email = models.EmailField()
    invited_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="+",
    )
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.PENDING)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["created_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["creator", "email"],
                condition=models.Q(creator__isnull=False),
                name="unique_manager_invitation_per_creator",
            ),
            models.UniqueConstraint(
                fields=["venue", "email"],
                condition=models.Q(venue__isnull=False),
                name="unique_manager_invitation_per_venue",
            ),
        ]

    def __str__(self):
        return f"{self.page}: {self.email} ({self.get_status_display()})"

    @property
    def page(self):
        return self.creator or self.venue


# ---------------------------------------------------------------------------
# Changes to approved profiles
# ---------------------------------------------------------------------------


@register_setting(icon="warning")
class ModerationSettings(BaseGenericSetting):
    """Switches for admins, under Settings > Moderation in the CMS."""

    alert_on_profile_changes = models.BooleanField(
        "Alert me when an approved profile changes",
        default=True,
        help_text="Covers a profile's name, images, and links. Alerts appear on the "
                  "dashboard, and go by email to the addresses in DJANGO_ADMINS.",
    )

    class Meta:
        verbose_name = "Moderation"


class ProfileChange(models.Model):
    """
    What changed on an approved profile since an admin last checked it. Written
    by watch_profile() in profile_changes.py.
    """

    MAX_LINES = 50

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    creator = models.ForeignKey(
        "creators.CreatorProfile",
        on_delete=models.CASCADE,
        null=True, blank=True,
        related_name="changes",
    )
    venue = models.ForeignKey(
        "venues.VenueProfile",
        on_delete=models.CASCADE,
        null=True, blank=True,
        related_name="changes",
    )
    changed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True, blank=True,
        related_name="+",
        help_text="Who made the latest change.",
    )
    details = models.TextField()
    is_checked = models.BooleanField("checked", default=False)
    emailed_at = models.DateTimeField(null=True, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-updated_at"]

    def __str__(self):
        return f"Changes to {self.profile}"

    @property
    def profile(self):
        return self.creator or self.venue

    def add(self, lines, user):
        every = self.details.splitlines() + lines
        if len(every) > self.MAX_LINES:
            # The first line shows how the profile started out.
            every = every[:1] + every[-(self.MAX_LINES - 1):]
        self.details = "\n".join(every)
        self.changed_by = user
