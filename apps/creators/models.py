import uuid

from django.conf import settings
from django.core.validators import FileExtensionValidator
from django.db import models
from django.urls import reverse

from simple_history.models import HistoricalRecords
from wagtail.fields import RichTextField
from wagtail.search import index

from apps.core.models import Address, PublishableProfile, SocialPlatform
from apps.core.slugs import unique_slug

from .seo import creator_ld


# ---------------------------------------------------------------------------
# Taxonomy models
# ---------------------------------------------------------------------------


class Discipline(models.Model):
    """Creative discipline: Musician, Visual Artist, Jeweler, Ceramicist, etc."""

    name = models.CharField(max_length=100, unique=True)
    slug = models.SlugField(unique=True)
    icon = models.CharField(
        max_length=50, blank=True,
        help_text="Icon identifier for UI (e.g., lucide icon name)",
    )
    description = models.TextField(blank=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name

    def save(self, *args, **kwargs):
        if not self.slug:
            self.slug = unique_slug(self, self.name, Discipline.objects.all(), fallback="discipline")
        super().save(*args, **kwargs)


class Genre(models.Model):
    """Musical/artistic genre or style."""

    name = models.CharField(max_length=100, unique=True)
    slug = models.SlugField(unique=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name

    def save(self, *args, **kwargs):
        if not self.slug:
            self.slug = unique_slug(self, self.name, Genre.objects.all(), fallback="genre")
        super().save(*args, **kwargs)


class Skill(models.Model):
    """A specific skill within a discipline."""

    name = models.CharField(max_length=100)
    slug = models.SlugField()
    discipline = models.ForeignKey(
        Discipline, on_delete=models.CASCADE, related_name="skills",
    )
    description = models.TextField(blank=True)

    class Meta:
        ordering = ["discipline__name", "name"]
        constraints = [
            models.UniqueConstraint(
                fields=["name", "discipline"],
                name="unique_skill_per_discipline",
            ),
        ]

    def __str__(self):
        return f"{self.name} ({self.discipline.name})"

    def save(self, *args, **kwargs):
        if not self.slug:
            self.slug = unique_slug(self, self.name, self.discipline.skills, fallback="skill")
        super().save(*args, **kwargs)


# ---------------------------------------------------------------------------
# CreatorProfile
# ---------------------------------------------------------------------------


class CreatorProfile(PublishableProfile, index.Indexed):
    """
    Unified profile for all types of creators: musicians, visual artists,
    jewelers, makers, bands, and collectives.
    Inherits slug, images, publishing, Stripe, and permissions from PublishableProfile.
    """

    # First parts of the other addresses under /creators/ (see urls.py).
    RESERVED_SLUGS = frozenset({
        "edit", "media", "setup", "social-links", "stats", "submit-for-review",
    })

    class ProfileType(models.TextChoices):
        INDIVIDUAL = "individual", "Individual"
        BAND = "band", "Band"
        COLLECTIVE = "collective", "Collective"

    # Null = an unclaimed profile: seeded by admins so the directory is
    # complete before its subject ever signs up; connected to an account
    # later via the claim flow (issue #19).
    # An account has one personal profile, and any number of bands and
    # collectives. Use main_for() or owned_by() rather than picking one.
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="owned_creator_profiles",
        null=True, blank=True,
        help_text="The owner/primary manager of this profile",
    )
    managers = models.ManyToManyField(
        settings.AUTH_USER_MODEL,
        blank=True,
        related_name="managed_creator_profiles",
    )
    display_name = models.CharField(max_length=255)
    profile_type = models.CharField(
        max_length=20,
        choices=ProfileType.choices,
        default=ProfileType.INDIVIDUAL,
    )
    bio = RichTextField(blank=True)
    disciplines = models.ManyToManyField(Discipline, blank=True, related_name="creators")
    genres = models.ManyToManyField(
        Genre, blank=True, related_name="creators",
        help_text="Optional; most relevant for musicians.",
    )
    skills = models.ManyToManyField(
        Skill, blank=True, related_name="creators",
        help_text="Specific skills across any discipline",
    )

    # Free-text for unlisted skills/genres
    other_skills = models.CharField(
        max_length=500, blank=True,
        help_text="Skills not in the list above (comma-separated)",
    )
    other_genres = models.CharField(
        max_length=500, blank=True,
        help_text="Genres not in the list above (comma-separated)",
    )

    # Location — freeform fields for identity/homecoming context
    location = models.CharField(max_length=255, blank=True, help_text="Current city/region")
    home_region = models.CharField(max_length=255, blank=True, help_text="Origin/roots")

    # Contact
    booking_email = models.EmailField(
        blank=True,
        help_text="Booking contact email (shown to venues on accepted bookings). Falls back to account email if blank.",
    )

    # Structured address for distance queries only (optional). INVARIANT
    # (issue #92): a creator's address is NEVER plotted on a public map or
    # rendered publicly — for many creators it's a home address, and exposing
    # it turns the app into a targeting tool. The creator coordinate picker
    # was deliberately deferred for the same reason. Do not add address/map
    # rendering to creator templates, serializers, or exports; the
    # test_address_privacy regression test guards this.
    address = models.ForeignKey(
        Address,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="creator_profiles",
    )

    # Wagtail search index
    # Also searched, with the names of things they ticked. See apps/core/search.py.
    SEARCH_LABELS = [
        "display_name", "location", "home_region", "disciplines__name", "genres__name", "skills__name",
    ]

    search_fields = [
        index.SearchField("display_name", boost=10),
        index.SearchField("bio"),
        index.SearchField("location"),
        index.SearchField("home_region"),
        index.FilterField("publish_status"),
        index.FilterField("profile_type"),
    ]

    history = HistoricalRecords(excluded_fields=["updated_at"])

    class Meta:
        ordering = ["-created_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["user"],
                condition=models.Q(profile_type="individual"),
                name="one_personal_profile_per_account",
                violation_error_message=(
                    "This account already has a personal profile. It can only have one, "
                    "plus any bands and collectives."
                ),
            ),
        ]

    def __str__(self):
        return self.display_name

    def get_absolute_url(self):
        return reverse("creators:detail", kwargs={"slug": self.slug})

    @classmethod
    def owned_by(cls, user):
        """The user's own profiles: the personal one first, then the oldest."""
        return cls.objects.filter(user=user).order_by(
            models.Case(
                models.When(profile_type=cls.ProfileType.INDIVIDUAL, then=0), default=1,
            ),
            "created_at",
        )

    @classmethod
    def main_for(cls, user):
        """The profile to use when the user hasn't said which, or None."""
        return cls.owned_by(user).first()

    def profile_in_the_way(self, user):
        if self.is_group:
            return None
        return type(self).objects.filter(
            user=user, profile_type=self.ProfileType.INDIVIDUAL,
        ).exclude(pk=self.pk).first()

    def structured_data(self):
        return creator_ld(self)

    def save(self, *args, **kwargs):
        if not self.slug:
            self.slug = self.generate_unique_slug(self.display_name)
        super().save(*args, **kwargs)

    # --- Properties ---

    @property
    def work(self):
        """Media in the order the page shows it: featured items first."""
        return sorted(self.media_items.all(), key=lambda item: not item.is_featured)

    @property
    def is_accepting_bookings(self):
        return self.availabilities.filter(
            is_active=True, availability_type__slug="available-for-booking",
        ).exists()

    @property
    def discipline_list(self):
        return ", ".join(d.name for d in self.disciplines.all())

    @property
    def skill_list(self):
        return ", ".join(s.name for s in self.skills.all())

    @property
    def skills_by_discipline(self):
        """Group this creator's skills by discipline for display."""
        grouped = {}
        for skill in self.skills.select_related("discipline").all():
            disc_name = skill.discipline.name
            if disc_name not in grouped:
                grouped[disc_name] = []
            grouped[disc_name].append(skill.name)
        return grouped

    def sync_disciplines_from_skills(self):
        """Add disciplines implied by selected skills (preserves manual ones)."""
        skill_disciplines = Discipline.objects.filter(
            skills__in=self.skills.all()
        ).distinct()
        for disc in skill_disciplines:
            self.disciplines.add(disc)

    @property
    def is_group(self):
        return self.profile_type in (self.ProfileType.BAND, self.ProfileType.COLLECTIVE)

    @property
    def active_members(self):
        return (
            self.members.filter(is_active=True)
            .exclude(member__publish_status="suppressed")
            .select_related("member")
            .order_by("sort_order")
        )

    @property
    def active_memberships(self):
        return (
            self.memberships.filter(is_active=True)
            .exclude(group__publish_status="suppressed")
            .select_related("group")
            .order_by("group__display_name")
        )

    @property
    def is_available_for_booking(self):
        """Quick check for the most common availability type."""
        return self.availabilities.filter(
            is_active=True,
            availability_type__slug="available-for-booking",
        ).exists()


# ---------------------------------------------------------------------------
# Related models
# ---------------------------------------------------------------------------


class CreatorSocialLink(models.Model):
    """A social media link on a creator's profile."""

    creator = models.ForeignKey(
        CreatorProfile, on_delete=models.CASCADE, related_name="social_links"
    )
    platform = models.CharField(max_length=20, choices=SocialPlatform.choices)
    url = models.URLField()
    sort_order = models.IntegerField(default=0)

    class Meta:
        ordering = ["sort_order", "platform"]

    def __str__(self):
        return f"{self.get_platform_display()} — {self.creator.display_name}"


class CreatorMembership(models.Model):
    """Links an individual creator to a band or collective with a role."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    group = models.ForeignKey(
        CreatorProfile, on_delete=models.CASCADE, related_name="members",
        help_text="The band or collective",
    )
    # Exactly one of member/guest_name is set (DB constraint below).
    # Guests are members without hub accounts — shown by name with no
    # profile link. guest_email enables converting the row to a real
    # membership when that person eventually signs up (issue #16).
    member = models.ForeignKey(
        CreatorProfile, on_delete=models.CASCADE, related_name="memberships",
        null=True, blank=True,
        help_text="The individual member",
    )
    guest_name = models.CharField(
        max_length=255, blank=True,
        help_text="Member without a hub account",
    )
    guest_email = models.EmailField(
        blank=True,
        help_text="Optional — lets the row be claimed when they sign up",
    )
    role = models.CharField(max_length=100, blank=True)
    is_active = models.BooleanField(default=True)
    sort_order = models.IntegerField(default=0)
    joined_date = models.DateField(null=True, blank=True)
    left_date = models.DateField(null=True, blank=True)

    class Meta:
        ordering = ["sort_order", "member__display_name"]
        constraints = [
            models.UniqueConstraint(
                fields=["group", "member"],
                name="unique_membership",
            ),
            models.CheckConstraint(
                condition=(
                    models.Q(member__isnull=False, guest_name="")
                    | (models.Q(member__isnull=True) & ~models.Q(guest_name=""))
                ),
                name="membership_member_xor_guest",
            ),
        ]
        verbose_name = "Membership"
        verbose_name_plural = "Memberships"

    @property
    def member_name(self):
        return self.member.display_name if self.member else self.guest_name

    def __str__(self):
        role_str = f" ({self.role})" if self.role else ""
        return f"{self.member_name} in {self.group.display_name}{role_str}"


# Uploads are served from our own domain, so a type the browser would run as
# a page (HTML, SVG) must never be accepted.
MEDIA_EXTENSIONS = {
    "image": ["jpg", "jpeg", "png", "gif", "webp", "avif", "heic", "heif"],
    "audio": ["mp3", "m4a", "aac", "wav", "flac", "ogg", "oga", "opus"],
    "video": ["mp4", "m4v", "mov", "webm", "ogv"],
}
ALL_MEDIA_EXTENSIONS = [e for group in MEDIA_EXTENSIONS.values() for e in group]


def media_type_for(filename):
    """"image", "audio", or "video" from a file name; None if not accepted."""
    extension = filename.rpartition(".")[2].lower() if "." in filename else ""
    for media_type, extensions in MEDIA_EXTENSIONS.items():
        if extension in extensions:
            return media_type
    return None


class MediaItem(models.Model):
    """A piece of media on a creator's profile."""

    class MediaType(models.TextChoices):
        AUDIO = "audio", "Audio"
        VIDEO = "video", "Video"
        IMAGE = "image", "Image"
        EMBED = "embed", "Embed"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    creator = models.ForeignKey(
        CreatorProfile, on_delete=models.CASCADE, related_name="media_items"
    )
    title = models.CharField(max_length=255)
    media_type = models.CharField(max_length=10, choices=MediaType.choices)
    file = models.FileField(
        upload_to="creators/media/", blank=True,
        validators=[FileExtensionValidator(ALL_MEDIA_EXTENSIONS)],
    )
    embed_url = models.URLField(blank=True, help_text="URL from SoundCloud, Bandcamp, YouTube, or Vimeo")
    embed_html = models.TextField(blank=True, help_text="Cached oEmbed HTML")
    thumbnail = models.ImageField(upload_to="creators/thumbnails/", blank=True)
    description = models.TextField(blank=True)
    sort_order = models.IntegerField(default=0)
    is_featured = models.BooleanField(default=False)
    # Shown only to signed-in people who say they're 18 or older.
    is_mature = models.BooleanField(
        "mature", default=False,
        help_text="Artistic nudity, or anything else meant for adults. Only members who "
                  "say they're 18 or older will see it. The title is always shown.",
    )
    mature_set_by_admin = models.BooleanField(
        default=False, editable=False,
        help_text="An admin marked this as Mature, so its creator can't undo it",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["sort_order", "-created_at"]

    def save(self, *args, **kwargs):
        # Optimize image files and thumbnails
        from apps.core.image_utils import optimize_image, MAX_MEDIA_SIZE, MAX_PROFILE_SIZE
        if self.file and self.media_type == self.MediaType.IMAGE:
            optimize_image(self.file, MAX_MEDIA_SIZE)
        if self.thumbnail:
            optimize_image(self.thumbnail, MAX_PROFILE_SIZE)
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.title} ({self.get_media_type_display()})"
