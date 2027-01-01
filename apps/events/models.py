import uuid

from django.conf import settings
from django.db import models
from django.urls import reverse
from django.utils import timezone
from django.utils.formats import date_format

from simple_history.models import HistoricalRecords
from wagtail.fields import RichTextField
from wagtail.search import index

from apps.core.blocks import blocked_pair
from apps.core.image_utils import MAX_POSTER_SIZE, optimize_upload
from apps.core.money import dollars
from apps.core.slugs import unique_slug
from apps.creators.models import CreatorProfile
from apps.venues.models import VenueProfile

from .ics import calendar_text
from .seo import event_ld


class EventSeries(models.Model):
    """
    A grouping of events under one banner (issue #45): multi-venue
    festivals, pop-up crawls, gallery walks. Purely a grouping — member
    events keep their own venue/location, lineup, and times, and
    overlapping times are deliberately allowed (Porchfest-style
    simultaneous sets are the point, not a conflict). Admin-managed for
    beta; organizer-facing creation comes later without schema changes.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    title = models.CharField(max_length=255)
    slug = models.SlugField(max_length=255, unique=True)
    description = RichTextField(blank=True)
    poster_image = models.ImageField(upload_to="events/series/", blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        # A festival's page outlives the admin account that set it up.
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="created_event_series",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["title"]
        verbose_name_plural = "Event series"

    def __str__(self):
        return self.title

    def get_absolute_url(self):
        return reverse("events:series_detail", kwargs={"slug": self.slug})

    def save(self, *args, **kwargs):
        if not self.slug:
            self.slug = unique_slug(
                self, self.title, EventSeries.objects.all(), fallback="series",
            )
        optimize_upload(self.poster_image, MAX_POSTER_SIZE)
        super().save(*args, **kwargs)


class Event(index.Indexed, models.Model):
    """A concert, art show, maker market, festival, or other gathering."""

    # First parts of the other addresses under /events/ (see urls.py).
    RESERVED_SLUGS = frozenset({
        "bookings", "calendar", "create", "endorse", "endorsement",
        "my-events", "past", "series",
    })

    class EventType(models.TextChoices):
        CONCERT = "concert", "Concert"
        ART_SHOW = "art_show", "Art Show"
        MARKET = "market", "Maker Market"
        FESTIVAL = "festival", "Festival"
        OPEN_MIC = "open_mic", "Open Mic"
        WORKSHOP = "workshop", "Workshop"
        OTHER = "other", "Other"

    class Ages(models.TextChoices):
        ALL = "all", "All ages"
        ADULTS = "18", "18+"
        DRINKING_AGE = "21", "21+"

        __empty__ = "Not stated"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    title = models.CharField(max_length=255)
    slug = models.SlugField(max_length=255, unique=True)
    description = RichTextField(blank=True)
    event_type = models.CharField(
        max_length=20, choices=EventType.choices, default=EventType.CONCERT
    )

    # Venue (nullable for virtual events and off-platform locations)
    venue = models.ForeignKey(
        VenueProfile,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="events",
    )

    # Off-platform location (issue #17): freeform place for events not at
    # a listed venue — street fairs, one-off spots, house shows. Recurring
    # real places (parks, halls) belong in the venue directory as unclaimed
    # listings instead. Never combined with a venue (DB constraint below).
    location_name = models.CharField(
        max_length=255, blank=True,
        help_text='Where it happens when not at a listed venue (e.g., "Seneca Street, Oil City")',
    )
    # Optional, for directions. Its presence is what gates public display —
    # leave it empty for locations that shouldn't publish an address
    # (e.g., house shows).
    location_address = models.ForeignKey(
        "core.Address",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="events",
    )

    # Organizers — an event can be organized by a creator, a venue, or both.
    # The created_by user is always tracked for permission purposes.
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="created_events",
        help_text="The user who created this event (for permissions)",
    )
    organizing_creator = models.ForeignKey(
        CreatorProfile,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="organized_events",
        help_text="Creator or collective organizing this event",
    )
    organizing_venue = models.ForeignKey(
        VenueProfile,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="organized_events",
        help_text="Venue organizing this event (can differ from host venue)",
    )

    # Series membership (issue #45): festivals and pop-up crawls group
    # many events under one banner. Grouping only — nothing else changes.
    series = models.ForeignKey(
        "EventSeries",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="events",
    )

    # Timing
    start_datetime = models.DateTimeField()
    end_datetime = models.DateTimeField(null=True, blank=True)
    doors_time = models.TimeField(null=True, blank=True)

    # Admission
    is_free = models.BooleanField(default=True)
    ticket_price_cents = models.PositiveIntegerField(
        null=True, blank=True,
        help_text="Price in cents (e.g., 1500 = $15.00)",
    )
    ticket_url = models.URLField(blank=True, help_text="External ticket link")
    ages = models.CharField("who can come", max_length=3, choices=Ages.choices, blank=True)

    # Media
    poster_image = models.ImageField(upload_to="events/posters/", blank=True)

    # Creators performing/exhibiting (through EventSlot for scheduling)
    creators = models.ManyToManyField(
        CreatorProfile, through="EventSlot", blank=True, related_name="events"
    )

    # Lifecycle (issue #20): cancelled/postponed events stay listed with a
    # badge instead of vanishing — unpublishing reads as a data error.
    class Status(models.TextChoices):
        SCHEDULED = "scheduled", "Scheduled"
        CANCELLED = "cancelled", "Cancelled"
        POSTPONED = "postponed", "Postponed"

    status = models.CharField(
        max_length=20, choices=Status.choices, default=Status.SCHEDULED,
    )

    # Set automatically when an edit changes the place (issue #44): a
    # human-readable snapshot of where the event used to be, driving the
    # "New location / moved from X" notice so nobody drives to the old spot.
    previous_location = models.CharField(max_length=255, blank=True)

    # Status
    is_published = models.BooleanField(default=False)
    # Set while the creator's suspension is what keeps this event off the site.
    hidden_by_suspension = models.BooleanField(default=False, editable=False)
    # Published by a brand-new account, and not public until an admin approves
    # it. Set in publishing.py.
    awaiting_review = models.BooleanField(default=False, editable=False)
    # A venue that took this event off its page. It can't be listed there again.
    removed_by_venue = models.ForeignKey(
        VenueProfile,
        on_delete=models.SET_NULL,
        null=True,
        editable=False,
        related_name="+",
    )
    # When followers were told about this event. See fan_notices.py.
    followers_told_at = models.DateTimeField(null=True, editable=False)

    # Virtual event support
    is_virtual = models.BooleanField(default=False)
    stream_url = models.URLField(blank=True)

    # Timestamps
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    # Search
    search_fields = [
        index.SearchField("title", boost=10),
        index.SearchField("description"),
        index.FilterField("is_published"),
        index.FilterField("event_type"),
        index.FilterField("start_datetime"),
        index.FilterField("end_datetime"),
    ]

    class Meta:
        ordering = ["start_datetime"]
        constraints = [
            models.CheckConstraint(
                condition=~(models.Q(venue__isnull=False) & ~models.Q(location_name="")),
                name="event_venue_or_location_not_both",
            ),
        ]

    def __str__(self):
        return self.title

    @property
    def location_display(self):
        """Human-readable place: venue name, freeform location, or virtual."""
        if self.venue:
            return self.venue.name
        if self.location_name:
            return self.location_name
        if self.is_virtual:
            return "Virtual"
        return ""

    @staticmethod
    def not_over(now=None):
        """
        A filter for events still worth listing: those to come, and those under
        way until they end. One with no end time is over once it starts.
        """
        now = now or timezone.now()
        return models.Q(start_datetime__gte=now) | models.Q(end_datetime__gte=now)

    @property
    def is_over(self):
        """The opposite of not_over(), for one event."""
        return max(self.start_datetime, self.end_datetime or self.start_datetime) < timezone.now()

    @property
    def on_now(self):
        """"On now, until Friday, March 5", or "" when it isn't."""
        now = timezone.now()
        if self.status != self.Status.SCHEDULED or not self.end_datetime:
            return ""
        if not self.start_datetime <= now <= self.end_datetime:
            return ""
        end = timezone.localtime(self.end_datetime)
        if end.date() == timezone.localdate():
            return f"On now, until {date_format(end, 'g:i A')}"
        other_year = ", Y" if end.year != timezone.localdate().year else ""
        return f"On now, until {date_format(end, 'l, F j' + other_year)}"

    @property
    def ends_on_another_day(self):
        return bool(self.end_datetime) and (
            timezone.localdate(self.end_datetime) != timezone.localdate(self.start_datetime))

    @property
    def share_summary(self):
        """When and where, on one line, for link previews and shared posts."""
        when = date_format(timezone.localtime(self.start_datetime), "l, F j, Y, g:i A")
        summary = ", ".join(filter(None, [when, self.location_display]))
        if self.status in (self.Status.CANCELLED, self.Status.POSTPONED):
            return f"{self.get_status_display()}: {summary}"
        return summary

    @property
    def map_address(self):
        """The Address to plot / route to — the host venue's, or the
        off-venue location. None for virtual or location-less events."""
        return self.venue.address if self.venue else self.location_address

    @property
    def directions_url(self):
        """Directions to wherever the event is, honoring the accurate
        stored coordinates (see Address.directions_url)."""
        return self.map_address.directions_url if self.map_address else ""

    def get_absolute_url(self):
        return reverse("events:detail", kwargs={"slug": self.slug})

    def structured_data(self):
        return event_ld(self)

    def to_ics(self, base_url=""):
        """This event as an iCalendar file (issue #22)."""
        return calendar_text([self], base_url)

    def save(self, *args, **kwargs):
        if not self.slug:
            self.slug = unique_slug(
                self, self.title, Event.objects.all(),
                fallback="event", reserved=self.RESERVED_SLUGS,
            )
        optimize_upload(self.poster_image, MAX_POSTER_SIZE)
        if self.is_published:
            # Someone else who manages it put it back.
            self.hidden_by_suspension = False
            self.awaiting_review = False
        super().save(*args, **kwargs)

    def can_be_edited_by(self, user):
        """Check if a user has permission to edit this event."""
        if user == self.created_by:
            return True
        if self.organizing_creator and self.organizing_creator.can_be_edited_by(user):
            return True
        if self.organizing_venue and self.organizing_venue.can_be_edited_by(user):
            return True
        return False

    def can_be_deleted_by(self, user):
        """Whoever added it, and the owner of a page that runs it. Managers can cancel it."""
        pages = filter(None, [self.organizing_creator, self.organizing_venue])
        return user == self.created_by or user.pk in [page.user_id for page in pages]

    def can_change_organizer(self, user):
        """Not everyone who can edit: a manager could take the event from the page's owner."""
        page = self.organizing_creator
        return user == self.created_by or bool(page and page.user_id == user.pk)

    def can_be_viewed_by(self, user):
        """Before an event is public, its organizers and performers can see it."""
        if self.is_published:
            return True
        if not user.is_authenticated:
            return False
        if self.can_be_edited_by(user) or (self.awaiting_review and user.is_staff):
            return True
        return not self.hidden_by_suspension and self.slots_for(user).exists()

    @classmethod
    def editable_by(cls, user):
        """Events the user can edit. Keep in step with can_be_edited_by()."""
        return cls.objects.filter(
            models.Q(created_by=user)
            | models.Q(organizing_creator__user=user)
            | models.Q(organizing_creator__managers=user)
            | models.Q(organizing_venue__user=user)
            | models.Q(organizing_venue__managers=user)
        ).distinct()

    @property
    def ticket_price_display(self):
        if self.is_free:
            return "Free"
        if self.ticket_price_cents:
            return dollars(self.ticket_price_cents)
        return "TBA"

    @property
    def lineup(self):
        """The slots to show publicly. Leaves out performers whose profile is hidden."""
        return self.all_slots.exclude(creator__publish_status="suppressed")

    @property
    def all_slots(self):
        return self.slots.select_related("creator", "venue_area").order_by("sort_order", "start_time")

    def slots_for(self, user):
        """The slots this user can answer for, as the performer or their manager."""
        return self.all_slots.filter(
            EventSlot.performed_by(user)
        ).exclude(status=EventSlot.Status.CANCELLED).distinct()

    @property
    def public_organizers(self):
        """The pages to name as organizers: only those that visitors can open."""
        return [
            page for page in (self.organizing_creator, self.organizing_venue)
            if page and page.is_published
        ]


class EventSlot(models.Model):
    """
    A creator's slot within an event. Supports multi-stage, multi-area
    scheduling. No unique constraint on (event, creator) — a creator can
    have multiple slots (e.g., acoustic set at 6pm, electric set at 10pm).
    """

    class Status(models.TextChoices):
        CONFIRMED = "confirmed", "Confirmed"
        PENDING = "pending", "Pending"
        CANCELLED = "cancelled", "Cancelled"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    event = models.ForeignKey(Event, on_delete=models.CASCADE, related_name="slots")
    # Exactly one of creator/guest_name is set (DB constraint below).
    # Guests are performers without hub profiles — touring headliners,
    # one-off acts — shown by name with no profile link (issue #18).
    creator = models.ForeignKey(
        CreatorProfile, on_delete=models.CASCADE, related_name="event_slots",
        null=True, blank=True,
    )
    guest_name = models.CharField(
        max_length=255, blank=True,
        help_text="Performer not on the hub (e.g., a touring act)",
    )

    start_time = models.TimeField(null=True, blank=True)
    end_time = models.TimeField(null=True, blank=True)
    venue_area = models.ForeignKey(
        "venues.VenueArea",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="event_slots",
        help_text="The area within the venue (e.g., Main Stage, Gallery Room)",
    )
    set_description = models.CharField(
        max_length=255, blank=True,
        help_text="e.g., Acoustic Set, DJ Set, Live Painting",
    )
    sort_order = models.IntegerField(default=0)
    status = models.CharField(
        max_length=20, choices=Status.choices, default=Status.PENDING
    )
    # When this performer's followers were told. See fan_notices.py.
    followers_told_at = models.DateTimeField(null=True, editable=False)

    class Meta:
        ordering = ["sort_order", "start_time"]
        constraints = [
            models.CheckConstraint(
                condition=(
                    models.Q(creator__isnull=False, guest_name="")
                    | (models.Q(creator__isnull=True) & ~models.Q(guest_name=""))
                ),
                name="slot_creator_xor_guest",
            ),
        ]

    @staticmethod
    def performed_by(user):
        return models.Q(creator__user=user) | models.Q(creator__managers=user)

    @property
    def performer_name(self):
        return self.creator.display_name if self.creator else self.guest_name

    def __str__(self):
        desc = f" — {self.set_description}" if self.set_description else ""
        return f"{self.performer_name} at {self.event.title}{desc}"


# ---------------------------------------------------------------------------
# BookingRequest (bidirectional: creator→venue or venue→creator)
# ---------------------------------------------------------------------------


class BookingRequest(models.Model):
    """
    A booking inquiry between a creator and a venue. Bidirectional:
    a creator can request to book at a venue, or a venue can invite
    a creator. The initiator is tracked to determine direction.
    """

    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        ACCEPTED = "accepted", "Accepted"
        DECLINED = "declined", "Declined"
        WITHDRAWN = "withdrawn", "Withdrawn"
        EXPIRED = "expired", "Expired"

    class Direction(models.TextChoices):
        CREATOR_TO_VENUE = "creator_to_venue", "Creator → Venue"
        VENUE_TO_CREATOR = "venue_to_creator", "Venue → Creator"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)

    # Both parties are always set regardless of who initiated
    venue = models.ForeignKey(
        VenueProfile,
        on_delete=models.CASCADE,
        related_name="booking_requests",
    )
    creator = models.ForeignKey(
        CreatorProfile,
        on_delete=models.CASCADE,
        related_name="booking_requests",
    )

    # Who started this conversation
    initiated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="initiated_booking_requests",
    )
    direction = models.CharField(
        max_length=20,
        choices=Direction.choices,
        help_text="Whether the creator reached out or the venue did",
    )

    # Request details
    event_type = models.CharField(
        max_length=20,
        choices=Event.EventType.choices,
        default=Event.EventType.CONCERT,
    )
    # Deliberately freeform, not structured dates — rationale and revisit
    # criteria recorded in issue #25.
    preferred_dates = models.TextField(
        help_text="Preferred dates or date ranges, freeform text",
    )
    message = models.TextField(
        help_text="Introduction, details about the proposed event",
    )

    # Response
    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.PENDING,
    )
    response_message = models.TextField(
        blank=True,
        help_text="Reply from the receiving party",
    )
    responded_at = models.DateTimeField(null=True, blank=True)

    # If accepted, link to the resulting event
    resulting_event = models.ForeignKey(
        Event,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="booking_requests",
        help_text="The event created from this booking, if any",
    )

    # Timestamps
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    history = HistoricalRecords(excluded_fields=["updated_at"])

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        arrow = "→" if self.direction == self.Direction.CREATOR_TO_VENUE else "←"
        return f"{self.creator.display_name} {arrow} {self.venue.name} ({self.get_status_display()})"

    @property
    def is_creator_initiated(self):
        return self.direction == self.Direction.CREATOR_TO_VENUE

    @property
    def is_venue_initiated(self):
        return self.direction == self.Direction.VENUE_TO_CREATOR

    @property
    def recipient_email(self):
        """
        Return the email address of the party who should be notified.
        Creator-initiated → venue's booking email.
        Venue-initiated → creator's booking email (falls back to account email).
        """
        if self.is_creator_initiated:
            return self.venue.booking_email
        return self.creator.booking_email or self.creator.user.email

    def can_be_viewed_by(self, user):
        """Both parties and their managers can view the request."""
        if user == self.initiated_by:
            return True
        if self.creator.can_be_edited_by(user):
            return True
        if self.venue.can_be_edited_by(user):
            return True
        return False

    def sides_of(self, user):
        """Which parties the user speaks for. Someone can run both."""
        return {
            side for side, profile in (("creator", self.creator), ("venue", self.venue))
            if profile.can_be_edited_by(user)
        }

    def feedback_for(self, user):
        """What the other party wrote. A colleague's feedback isn't theirs."""
        mine = self.sides_of(user)
        for feedback in self.feedback.exclude(author=user).select_related("author"):
            theirs = self.sides_of(feedback.author)
            if theirs - mine or (theirs and len(mine) == 2):
                return feedback
        return None

    def can_be_responded_to_by(self, user):
        """Only the receiving party (not the initiator) can accept/decline."""
        if self.is_creator_initiated:
            return self.venue.can_be_edited_by(user)
        return self.creator.can_be_edited_by(user)


class BookingFeedback(models.Model):
    """
    Private feedback left after a booking is completed.
    Each party can leave one feedback per booking — visible only to the other party.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    booking = models.ForeignKey(
        BookingRequest, on_delete=models.CASCADE, related_name="feedback",
    )
    author = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="booking_feedback_given",
    )
    body = models.TextField(help_text="Private feedback visible only to the other party")
    would_work_again = models.BooleanField(
        default=True, help_text="Would you work with this creator/venue again?",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["booking", "author"],
                name="one_feedback_per_party_per_booking",
            ),
        ]

    def __str__(self):
        return f"Feedback on {self.booking} by {self.author}"


class Endorsement(models.Model):
    """
    A public endorsement between a creator and a venue.
    Positive-only — like a recommendation. Displayed on both profiles.
    No ratings or negative reviews by design; rationale in issue #26.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    creator = models.ForeignKey(
        "creators.CreatorProfile", on_delete=models.CASCADE, related_name="endorsements",
    )
    venue = models.ForeignKey(
        "venues.VenueProfile", on_delete=models.CASCADE, related_name="endorsements",
    )
    author = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="endorsements_given",
    )
    body = models.TextField(help_text="A short recommendation or positive experience")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["creator", "venue", "author"],
                name="one_endorsement_per_relationship",
            ),
        ]

    def __str__(self):
        return f"Endorsement: {self.creator.display_name} & {self.venue.name}"

    @classmethod
    def visible(cls):
        """Leaves out suspended authors, hidden profiles, and pairs with a block."""
        return cls.objects.exclude(
            author__profile__is_suspended=True
        ).exclude(
            creator__publish_status="suppressed"
        ).exclude(
            venue__publish_status="suppressed"
        ).exclude(
            blocked_pair("creator__user", "venue__user")
        ).exclude(
            blocked_pair("creator__user", "author")
        ).exclude(
            blocked_pair("venue__user", "author")
        ).select_related("creator__user", "venue__user", "author")

    @property
    def is_from_creator(self):
        return self.author == self.creator.user

    @property
    def is_from_venue(self):
        return self.author == self.venue.user


class EventRSVP(models.Model):
    """
    A fan's RSVP to an event — the event-level demand signal the app
    otherwise lacks (issue #85). Doubles as the attribution basis for
    "the festival drove this crowd" and as the precise audience for
    event-change notifications (people who said they'd go get told when
    it moves or cancels).
    """

    class Status(models.TextChoices):
        GOING = "going", "Going"
        INTERESTED = "interested", "Interested"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    event = models.ForeignKey(
        Event, on_delete=models.CASCADE, related_name="rsvps"
    )
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE,
        related_name="event_rsvps",
    )
    status = models.CharField(
        max_length=20, choices=Status.choices, default=Status.GOING
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["event", "user"], name="unique_rsvp_per_user_event"
            ),
        ]

    def __str__(self):
        return f"{self.user} — {self.get_status_display()} — {self.event.title}"


class EventView(models.Model):
    """
    Daily view count for an event — the event-level analogue of core's
    ProfileView (issue #85). One row per event per day. Feeds the venue
    engagement dashboard's "the hub drove this crowd" attribution.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    event = models.ForeignKey(
        Event, on_delete=models.CASCADE, related_name="view_counts"
    )
    date = models.DateField()
    count = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ["-date"]
        constraints = [
            models.UniqueConstraint(
                fields=["event", "date"], name="unique_event_view_per_day"
            ),
        ]

    def __str__(self):
        return f"{self.event.title} — {self.date}: {self.count} views"

    @classmethod
    def record_view(cls, event):
        """Increment today's view count for an event."""
        from django.utils import timezone
        obj, _ = cls.objects.get_or_create(event=event, date=timezone.localdate())
        cls.objects.filter(pk=obj.pk).update(count=models.F("count") + 1)
