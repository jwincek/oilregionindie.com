import uuid

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import EmailValidator, URLValidator
from django.db import models
from django.urls import reverse
from django.utils import timezone

from simple_history.models import HistoricalRecords
from wagtail.fields import RichTextField
from wagtail.search import index

from apps.core.image_utils import MAX_PRODUCT_SIZE, optimize_upload
from apps.core.models import Address, PublishableProfile, SocialPlatform
from apps.core.money import dollars
from apps.core.slugs import unique_slug

from .seo import venue_ld


# ---------------------------------------------------------------------------
# Amenity
# ---------------------------------------------------------------------------


class Amenity(models.Model):
    """Venue amenity: PA System, Stage, Parking, Green Room, etc."""

    name = models.CharField(max_length=100, unique=True)
    slug = models.SlugField(unique=True)
    icon = models.CharField(max_length=50, blank=True)

    class Meta:
        ordering = ["name"]
        verbose_name_plural = "Amenities"

    def __str__(self):
        return self.name

    def save(self, *args, **kwargs):
        if not self.slug:
            self.slug = unique_slug(self, self.name, Amenity.objects.all(), fallback="amenity")
        super().save(*args, **kwargs)


# ---------------------------------------------------------------------------
# VenueProfile
# ---------------------------------------------------------------------------


class VenueProfile(PublishableProfile, index.Indexed):
    """
    A venue, gallery, cafe, bar, or community space that hosts events.
    Inherits slug, images, publishing, Stripe, and permissions from PublishableProfile.
    """

    RESERVED_SLUGS = frozenset({"setup"})  # /venues/setup/

    class VenueType(models.TextChoices):
        BAR = "bar", "Bar"
        CAFE = "cafe", "Café"
        GALLERY = "gallery", "Gallery"
        THEATER = "theater", "Theater"
        OUTDOOR = "outdoor", "Outdoor Space"
        COMMUNITY_SPACE = "community_space", "Community Space"
        OTHER = "other", "Other"

    # Null = an unclaimed venue listing: seeded by admins so the local
    # spots exist in the directory before their owners register (issue #19).
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="venue_profiles",
        null=True, blank=True,
        help_text="The owner/primary manager of this venue",
    )
    managers = models.ManyToManyField(
        settings.AUTH_USER_MODEL,
        blank=True,
        related_name="managed_venue_profiles",
    )
    name = models.CharField(max_length=255)
    description = RichTextField(blank=True)
    venue_type = models.CharField(
        max_length=20, choices=VenueType.choices, default=VenueType.OTHER
    )

    # Address (structured, geocodable)
    address = models.ForeignKey(
        Address,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="venue_profiles",
    )

    # Legacy / convenience fields for quick access without joining Address
    # These can be auto-synced from the Address on save if desired
    city = models.CharField(max_length=100)
    state = models.CharField(max_length=50)

    capacity = models.PositiveIntegerField(null=True, blank=True)

    # Amenities (structured, filterable)
    amenities = models.ManyToManyField(Amenity, blank=True, related_name="venues")

    # A short note for this week's specials and the like, which belong here and
    # not in the event listings. It leaves the page after its last day, and is
    # kept out of search and feeds.
    now_text = models.CharField("What's on now", max_length=300, blank=True)
    now_until = models.DateField("Last day to show it", null=True, blank=True)

    # booking_contact replaced by VenueContact model below

    # Search
    search_fields = [
        index.SearchField("name", boost=10),
        index.SearchField("description"),
        index.SearchField("city"),
        index.SearchField("state"),
        index.FilterField("publish_status"),
        index.FilterField("venue_type"),
    ]

    history = HistoricalRecords(excluded_fields=["updated_at"])

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name

    def get_absolute_url(self):
        return reverse("venues:detail", kwargs={"slug": self.slug})

    def structured_data(self):
        return venue_ld(self)

    def save(self, *args, **kwargs):
        if not self.slug:
            self.slug = self.generate_unique_slug(self.name)
        super().save(*args, **kwargs)

    @property
    def whats_on_now(self):
        """The note, or nothing once its last day is over."""
        if self.now_until and self.now_until >= timezone.localdate():
            return self.now_text
        return ""

    @property
    def full_address(self):
        """Use the Address model's full_display if available, otherwise fallback."""
        if self.address:
            return self.address.full_display
        parts = [self.city, self.state]
        return ", ".join(p for p in parts if p)

    @property
    def amenity_list(self):
        return ", ".join(a.name for a in self.amenities.all())

    @property
    def booking_email(self):
        """
        Return the primary booking email for notifications.
        Falls back to the venue owner's email if no booking contact exists.
        """
        booking_contact = self.contacts.filter(
            contact_type=VenueContact.ContactType.BOOKING,
            method=VenueContact.Method.EMAIL,
            is_public=True,
        ).first()
        if booking_contact:
            return booking_contact.value
        return self.user.email

    def public_links(self):
        forms = self.contacts.filter(method=VenueContact.Method.FORM, is_public=True)
        featured = self.featured_items.exclude(link="")
        return (
            super().public_links()
            + [f"Contact form: {c.value}" for c in forms]
            + [f"Featured item: {item.link}" for item in featured]
        )

    @property
    def public_contacts(self):
        """All public contacts grouped by type for display."""
        return self.contacts.filter(is_public=True).order_by("sort_order")

    @property
    def is_accepting_bookings(self):
        """Quick check for the most common venue availability type."""
        return self.availabilities.filter(
            is_active=True,
            availability_type__slug="accepting-booking-requests",
        ).exists()


# ---------------------------------------------------------------------------
# VenueContact
# ---------------------------------------------------------------------------


class VenueContact(models.Model):
    """
    A contact method for a venue. Venues can have multiple contacts
    for different purposes (booking, general inquiries, press, technical)
    and multiple methods per purpose (email AND phone for booking).
    """

    class ContactType(models.TextChoices):
        BOOKING = "booking", "Booking"
        GENERAL = "general", "General Inquiries"
        PRESS = "press", "Press / Media"
        TECHNICAL = "technical", "Technical / Sound"
        GALLERY = "gallery", "Gallery / Exhibition"
        EVENTS = "events", "Events"
        OTHER = "other", "Other"

    class Method(models.TextChoices):
        EMAIL = "email", "Email"
        PHONE = "phone", "Phone"
        FORM = "form", "Contact Form (URL)"

    venue = models.ForeignKey(
        VenueProfile, on_delete=models.CASCADE, related_name="contacts"
    )
    contact_type = models.CharField(max_length=20, choices=ContactType.choices)
    method = models.CharField(max_length=10, choices=Method.choices, default=Method.EMAIL)
    value = models.CharField(
        max_length=255,
        help_text="Email address, phone number, or URL depending on method",
    )
    name = models.CharField(
        max_length=255, blank=True,
        help_text="Contact person's name (optional)",
    )
    is_public = models.BooleanField(
        default=True,
        help_text="Show on public venue page. Uncheck for contacts only visible to confirmed performers.",
    )
    notes = models.CharField(
        max_length=255, blank=True,
        help_text="e.g., 'Best reached after 2pm', 'For shows only, not private events'",
    )
    sort_order = models.IntegerField(default=0)

    class Meta:
        ordering = ["sort_order", "contact_type", "method"]

    def clean(self):
        """The public page turns the value into a link, so check it is one."""
        super().clean()
        validate = {
            self.Method.EMAIL: EmailValidator("Enter a valid email address."),
            self.Method.FORM: URLValidator(
                schemes=["http", "https"],
                message="Enter a full web address, starting with https://",
            ),
        }.get(self.method)
        if validate and self.value:
            try:
                validate(self.value)
            except ValidationError as error:
                raise ValidationError({"value": error.messages})

    @property
    def has_web_address(self):
        """Whether a contact form link is safe to print, for older rows."""
        return self.value.lower().startswith(("https://", "http://"))

    def __str__(self):
        name_str = f" ({self.name})" if self.name else ""
        return f"{self.get_contact_type_display()} — {self.get_method_display()}{name_str}"

    @property
    def display_value(self):
        """Format the value for display based on method."""
        if self.method == self.Method.EMAIL:
            return self.value
        elif self.method == self.Method.PHONE:
            return self.value
        elif self.method == self.Method.FORM:
            return "Contact Form"
        return self.value


# ---------------------------------------------------------------------------
# Related models
# ---------------------------------------------------------------------------


class VenueSocialLink(models.Model):
    """A social media link on a venue's profile."""

    venue = models.ForeignKey(
        VenueProfile, on_delete=models.CASCADE, related_name="social_links"
    )
    platform = models.CharField(max_length=20, choices=SocialPlatform.choices)
    url = models.URLField()
    sort_order = models.IntegerField(default=0)

    class Meta:
        ordering = ["sort_order", "platform"]

    def __str__(self):
        return f"{self.get_platform_display()} — {self.venue.name}"


class FeaturedItem(models.Model):
    """
    Something a venue shows on its page: merch, a signature dish, art on the
    walls. Nothing is sold through the hub, so there is no order or payment.
    """

    MAX_PER_VENUE = 6

    venue = models.ForeignKey(
        VenueProfile, on_delete=models.CASCADE, related_name="featured_items"
    )
    name = models.CharField(max_length=100)
    image = models.ImageField("Photo", upload_to="venues/featured/")
    description = models.CharField(max_length=200, blank=True)
    price_cents = models.PositiveIntegerField(null=True, blank=True)
    link = models.URLField("Link to buy it or learn more", blank=True)
    where = models.CharField("Where to get it", max_length=80, blank=True)
    sort_order = models.IntegerField("Order", default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["sort_order", "created_at"]

    def __str__(self):
        return f"{self.name} ({self.venue.name})"

    def save(self, *args, **kwargs):
        optimize_upload(self.image, MAX_PRODUCT_SIZE)
        super().save(*args, **kwargs)

    @property
    def price_display(self):
        return "" if self.price_cents is None else dollars(self.price_cents)


class VenueArea(models.Model):
    """A distinct area within a venue: Main Stage, Gallery Room, Patio, etc."""

    venue = models.ForeignKey(
        VenueProfile, on_delete=models.CASCADE, related_name="areas"
    )
    name = models.CharField(max_length=100)
    description = models.TextField(blank=True)
    capacity = models.PositiveIntegerField(null=True, blank=True)
    sort_order = models.IntegerField(default=0)

    class Meta:
        ordering = ["sort_order", "name"]
        constraints = [
            models.UniqueConstraint(
                fields=["venue", "name"],
                name="unique_area_per_venue",
            ),
        ]

    def __str__(self):
        return f"{self.name} ({self.venue.name})"
