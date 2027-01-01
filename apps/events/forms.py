from django import forms
from django.db.models import Q

from apps.core.blocks import is_blocked_between
from apps.core.forms import BlockedWordsMixin
from apps.core.names import pages_named
from apps.core.rich_text import RichTextarea

from .models import BookingFeedback, BookingRequest, Endorsement, Event, EventSlot


class SameNameMixin:
    """
    Somebody typed the name of a page that is on the hub. Picking the page lets
    its owner know, so ask, and offer a box to tick if it's someone else.
    """

    def ask_if_same(self, field, kind, label, message):
        name, box = self.cleaned_data.get(field), f"other_{kind}"
        if not name or field in self.errors or field not in self.changed_data:
            return
        if not (pages := pages_named(name, kinds=[kind])):
            return
        self.fields[box] = forms.BooleanField(required=False, label=label)
        order = [*self.fields]
        order.insert(order.index(field) + 1, box)
        self.order_fields(order[:-1])
        if not self.data.get(self.add_prefix(box)):
            self.add_error(field, message.format(page=pages[0]))


class EventForm(SameNameMixin, BlockedWordsMixin, forms.ModelForm):
    no_blocked_words = ("title", "location_name", "location_street", "location_city", "location_state")

    # Optional address for off-platform locations, presented inline like
    # the venue form does (creates/updates an Address on save). Leaving
    # these empty keeps the address private — e.g. house shows.
    location_street = forms.CharField(
        required=False,
        widget=forms.TextInput(attrs={"class": "form-input", "placeholder": "Street address (optional, shown for directions)"}),
        label="Location street",
    )
    location_city = forms.CharField(
        required=False,
        widget=forms.TextInput(attrs={"class": "form-input", "placeholder": "City"}),
        label="Location city",
    )
    location_state = forms.CharField(
        required=False,
        widget=forms.TextInput(attrs={"class": "form-input", "placeholder": "State"}),
        label="Location state",
    )

    price_dollars = forms.DecimalField(
        required=False,
        min_value=0,
        max_digits=7,
        decimal_places=2,
        widget=forms.NumberInput(attrs={
            "class": "form-input",
            "placeholder": "0.00",
            "step": "0.01",
            "min": "0",
        }),
        label="Ticket Price ($)",
        help_text="Leave blank for free events.",
    )

    class Meta:
        model = Event
        fields = [
            "title",
            "event_type",
            "venue",
            "location_name",
            "status",
            "description",
            "start_datetime",
            "end_datetime",
            "doors_time",
            "is_free",
            "ticket_url",
            "ages",
            "poster_image",
            "is_virtual",
            "stream_url",
            "is_published",
        ]
        help_texts = {
            "ages": "Shown on the event, so families know before they travel. Check the venue's own rule.",
            "event_type": (
                "Events are for something happening: a show, a class, an exhibit, a market. "
                "Menus, drink specials, and sales belong on your own page."
            ),
            "end_datetime": (
                "Optional, but worth adding: the event stays listed until it ends. "
                "Without one, it comes off the list when it starts."
            ),
        }
        widgets = {
            "title": forms.TextInput(attrs={"class": "form-input", "placeholder": "Event name"}),
            "description": RichTextarea(attrs={"class": "form-textarea", "rows": 4, "placeholder": "Describe the event..."}),
            "event_type": forms.Select(attrs={"class": "form-select"}),
            "venue": forms.Select(attrs={"class": "form-select"}),
            "location_name": forms.TextInput(attrs={
                "class": "form-input",
                "placeholder": 'e.g., "Seneca Street, Oil City" — for events not at a listed venue',
            }),
            "status": forms.Select(attrs={"class": "form-select"}),
            "start_datetime": forms.DateTimeInput(attrs={"class": "form-input", "type": "datetime-local"}),
            "end_datetime": forms.DateTimeInput(attrs={"class": "form-input", "type": "datetime-local"}),
            "doors_time": forms.TimeInput(attrs={"class": "form-input", "type": "time"}),
            "ticket_url": forms.URLInput(attrs={"class": "form-input", "placeholder": "https://tickets.example.com"}),
            "ages": forms.Select(attrs={"class": "form-select"}),
            "stream_url": forms.URLInput(attrs={"class": "form-input", "placeholder": "https://"}),
        }

    def __init__(self, *args, user=None, choose_organizer=False, **kwargs):
        super().__init__(*args, **kwargs)
        self.user = user
        if choose_organizer:
            self._add_organizer_choice()
        if self.instance.awaiting_review:
            # Keep the box ticked, so fixing a typo doesn't withdraw the event.
            self.initial["is_published"] = True
        # Pre-populate price_dollars from existing cents value
        if self.instance and self.instance.pk and self.instance.ticket_price_cents:
            self.fields["price_dollars"].initial = self.instance.ticket_price_cents / 100
        # Only show published venues
        from apps.venues.models import VenueProfile
        self.fields["venue"].queryset = VenueProfile.objects.filter(
            publish_status="published"
        ).order_by("name")
        self.fields["venue"].required = False
        self.fields["venue"].empty_label = "— not at a listed venue? name the location below —"
        self.fields["is_published"].initial = True
        # The create wizard doesn't render status; absent input keeps the
        # model default instead of failing validation (see clean()).
        self.fields["status"].required = False
        # Pre-populate inline address fields when editing
        if self.instance and self.instance.pk and self.instance.location_address:
            addr = self.instance.location_address
            self.fields["location_street"].initial = addr.street
            self.fields["location_city"].initial = addr.city
            self.fields["location_state"].initial = addr.state

    def _add_organizer_choice(self):
        """Ask which profile an event is from, if there is more than one answer."""
        from apps.creators.models import CreatorProfile
        # An event being edited starts from the organizer it has, even one the user doesn't run.
        editing = not self.instance._state.adding
        self.main_profile = (
            self.instance.organizing_creator if editing else CreatorProfile.main_for(self.user))
        main = self.main_profile and self.main_profile.pk
        profiles = CreatorProfile.objects.filter(
            Q(pk__in=CreatorProfile.run_by(self.user).values("pk")) | Q(pk=main)
        ).order_by("display_name")
        if not profiles.exclude(pk=main).exists():
            return
        self.fields["organizer"] = forms.ModelChoiceField(
            queryset=profiles,
            # Someone else's event: without a page of theirs, they couldn't edit it again.
            required=editing and self.instance.created_by != self.user,
            initial=self.main_profile,
            empty_label="None of these",
            label="Who is organizing this?",
            help_text="Shown on the event page. Its followers are told if the event changes, and anyone who runs the page can edit the event.",
            widget=forms.Select(attrs={"class": "form-select"}),
        )
        self.order_fields(["title", "event_type", "organizer"])

    @property
    def organizing_creator(self):
        """The profile the event is from, once the form is valid."""
        if "organizer" in self.fields:
            return self.cleaned_data["organizer"]
        return self.main_profile

    def clean_venue(self):
        venue = self.cleaned_data.get("venue")
        if venue and venue.pk != self.instance.venue_id:
            if venue.pk == self.instance.removed_by_venue_id:
                raise forms.ValidationError(
                    f"{venue.name} removed this event from its page. Choose another place."
                )
            if self.user and is_blocked_between(self.user, venue.user):
                raise forms.ValidationError("You can't list an event at this venue.")
        return venue

    def clean(self):
        cleaned = super().clean()
        is_free = cleaned.get("is_free", True)
        price = cleaned.get("price_dollars")
        if not is_free and price:
            cleaned["ticket_price_cents"] = int(price * 100)
        else:
            cleaned["ticket_price_cents"] = 0

        start, end = cleaned.get("start_datetime"), cleaned.get("end_datetime")
        if start and end and end <= start:
            self.add_error("end_datetime", "The event has to end after it starts.")

        venue = cleaned.get("venue")
        location_name = (cleaned.get("location_name") or "").strip()
        if venue and location_name:
            self.add_error(
                "location_name", "Pick a listed venue or name a location — not both.",
            )
        has_address = any(
            (cleaned.get(f) or "").strip()
            for f in ("location_street", "location_city", "location_state")
        )
        if has_address and not location_name and "location_name" not in self.errors:
            raise forms.ValidationError(
                "Give the location a name to go with its address."
            )
        cleaned["location_name"] = location_name
        self.ask_if_same(
            "location_name", "venue", "This is a different place with the same name",
            "{page} is on the hub. Please choose it in the Venue list, or tick the box to say this is a different place.",
        )
        if not cleaned.get("status"):
            cleaned["status"] = Event.Status.SCHEDULED
        return cleaned

    def save(self, commit=True):
        from apps.core.models import Address

        event = super().save(commit=False)
        event.ticket_price_cents = self.cleaned_data.get("ticket_price_cents", 0)

        street = (self.cleaned_data.get("location_street") or "").strip()
        city = (self.cleaned_data.get("location_city") or "").strip()
        state = (self.cleaned_data.get("location_state") or "").strip()
        if event.location_name and (street or city or state):
            if event.location_address:
                addr = event.location_address
                addr.street, addr.city, addr.state = street, city, state
                addr.save(update_fields=["street", "city", "state"])
            else:
                event.location_address = Address.objects.create(
                    street=street, city=city, state=state,
                )
        else:
            event.location_address = None

        if commit:
            event.save()
            self.save_m2m()
        return event



class BookingRequestForm(BlockedWordsMixin, forms.ModelForm):
    """Form for creating a new booking request."""

    no_blocked_words = ("preferred_dates", "message")
    private_text = True

    class Meta:
        model = BookingRequest
        fields = [
            "event_type",
            "preferred_dates",
            "message",
        ]
        widgets = {
            "event_type": forms.Select(attrs={"class": "form-select"}),
            "preferred_dates": forms.Textarea(attrs={
                "class": "form-textarea", "rows": 3,
                "placeholder": "e.g., Any Friday in August, or specific dates",
            }),
            "message": forms.Textarea(attrs={
                "class": "form-textarea", "rows": 5,
                "placeholder": "Introduce yourself and describe what you have in mind.",
            }),
        }


class BookingResponseForm(BlockedWordsMixin, forms.Form):
    """Form for responding to a booking request (accept or decline)."""

    no_blocked_words = ("response_message",)
    private_text = True

    # Sent by the Accept and Decline buttons. Don't render this field too: a
    # blank hidden input would override whichever button was pressed.
    action = forms.ChoiceField(choices=[("accept", "Accept"), ("decline", "Decline")])
    response_message = forms.CharField(
        required=False,
        widget=forms.Textarea(attrs={
            "class": "form-textarea", "rows": 4,
            "placeholder": "Optional — add a message with your response.",
        }),
    )


class EventSlotForm(SameNameMixin, BlockedWordsMixin, forms.ModelForm):
    """Form for adding/editing a slot in an event lineup."""

    no_blocked_words = ("guest_name", "set_description")

    class Meta:
        model = EventSlot
        fields = [
            "creator",
            "guest_name",
            "start_time",
            "end_time",
            "venue_area",
            "set_description",
            "sort_order",
            "status",
        ]
        widgets = {
            "creator": forms.Select(attrs={"class": "form-select"}),
            "guest_name": forms.TextInput(attrs={
                "class": "form-input",
                "placeholder": "e.g., a touring act not on the hub",
            }),
            "start_time": forms.TimeInput(attrs={"class": "form-input", "type": "time"}),
            "end_time": forms.TimeInput(attrs={"class": "form-input", "type": "time"}),
            "venue_area": forms.Select(attrs={"class": "form-select"}),
            "set_description": forms.TextInput(attrs={
                "class": "form-input",
                "placeholder": "e.g., Acoustic Set, Live Painting",
            }),
            "sort_order": forms.NumberInput(attrs={"class": "form-input w-20"}),
            "status": forms.Select(attrs={"class": "form-select"}),
        }

    def __init__(self, *args, event=None, user=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.user = user
        self.organizers = [user, event.created_by if event else None]
        # Limit venue_area choices to the event's venue (if any)
        if event and event.venue:
            self.fields["venue_area"].queryset = event.venue.areas.all()
        else:
            self.fields["venue_area"].queryset = self.fields["venue_area"].queryset.none()
            self.fields["venue_area"].widget = forms.HiddenInput()
        # Only show published creators
        from apps.creators.models import CreatorProfile
        self.fields["creator"].queryset = CreatorProfile.objects.filter(
            publish_status="published"
        ).order_by("display_name")
        self.fields["creator"].empty_label = "— not on the hub? add a guest below —"

    def clean_creator(self):
        creator = self.cleaned_data.get("creator")
        if creator and "creator" in self.changed_data and any(
            is_blocked_between(organizer, creator.user) for organizer in self.organizers
        ):
            raise forms.ValidationError("You can't add this performer to the lineup.")
        return creator

    def clean(self):
        cleaned = super().clean()
        creator = cleaned.get("creator")
        guest = (cleaned.get("guest_name") or "").strip()
        # Attached to a field so the database rule's own wording isn't shown too.
        if creator and guest:
            self.add_error(
                "guest_name", "Pick a creator from the hub or enter a guest name — not both.",
            )
        elif not creator and not guest and not {"creator", "guest_name"} & set(self.errors):
            self.add_error(
                "creator", "Select a creator, or enter the performer's name as a guest.",
            )
        cleaned["guest_name"] = guest
        self.ask_if_same(
            "guest_name", "creator", "This is a different performer with the same name",
            "{page} is on the hub. Please choose them in the Creator list, or tick the box to say this is someone else.",
        )
        if (
            creator
            and cleaned.get("status") == EventSlot.Status.CONFIRMED
            and not creator.can_be_edited_by(self.user)
            and not self._already_confirmed(creator)
        ):
            # Only the performer can say they're playing.
            cleaned["status"] = EventSlot.Status.PENDING
        return cleaned

    def _already_confirmed(self, creator):
        return (
            self.instance.status == EventSlot.Status.CONFIRMED
            and self.instance.creator_id == creator.pk
        )


class BookingFeedbackForm(BlockedWordsMixin, forms.ModelForm):
    no_blocked_words = ("body",)
    private_text = True

    class Meta:
        model = BookingFeedback
        fields = ["body", "would_work_again"]
        widgets = {
            "body": forms.Textarea(attrs={
                "class": "form-textarea", "rows": 4,
                "placeholder": "Share your experience — only the other party will see this.",
            }),
        }
        labels = {
            "would_work_again": "Would you work together again?",
        }


class EndorsementForm(BlockedWordsMixin, forms.ModelForm):
    no_blocked_words = ("body",)

    class Meta:
        model = Endorsement
        fields = ["body"]
        widgets = {
            "body": forms.Textarea(attrs={
                "class": "form-textarea", "rows": 3,
                "placeholder": "A short recommendation based on your experience working together.",
            }),
        }
        labels = {
            "body": "Endorsement",
        }
