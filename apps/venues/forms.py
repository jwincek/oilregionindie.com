from datetime import timedelta
from decimal import Decimal

from django import forms
from django.utils import timezone

from apps.core.forms import BlockedWordsMixin
from apps.core.models import Address, BlockedWord
from apps.core.rich_text import RichTextarea, clean_html

from .models import FeaturedItem, VenueContact, VenueProfile, VenueSocialLink


class VenueProfileForm(BlockedWordsMixin, forms.ModelForm):
    """
    Venue profile form that also collects address fields inline.
    Creates or updates an Address object on save.
    """

    no_blocked_words = ("name",)

    # Address fields presented inline (not as a nested FK chooser)
    street = forms.CharField(
        required=False,
        widget=forms.Textarea(attrs={"class": "form-textarea", "rows": 2, "placeholder": "Street address"}),
    )
    address_city = forms.CharField(
        label="City",
        widget=forms.TextInput(attrs={"class": "form-input"}),
    )
    address_state = forms.CharField(
        label="State",
        widget=forms.TextInput(attrs={"class": "form-input"}),
    )
    zip_code = forms.CharField(
        required=False,
        widget=forms.TextInput(attrs={"class": "form-input"}),
    )
    # Map picker output — the owner drops/drags a pin (POI-aware search in
    # the template). Hidden; written by the picker JS. When pin_manual is
    # set, these coordinates override geocoding and stick.
    pin_lat = forms.DecimalField(required=False, max_digits=9, decimal_places=6, widget=forms.HiddenInput())
    pin_lng = forms.DecimalField(required=False, max_digits=9, decimal_places=6, widget=forms.HiddenInput())
    pin_manual = forms.BooleanField(required=False, widget=forms.HiddenInput())

    class Meta:
        model = VenueProfile
        fields = [
            "name",
            "description",
            "venue_type",
            "capacity",
            "website",
            "amenities",
            "profile_image",
            "header_image",
        ]
        widgets = {
            "name": forms.TextInput(attrs={"class": "form-input"}),
            "description": RichTextarea(attrs={"class": "form-textarea", "rows": 6}),
            "venue_type": forms.Select(attrs={"class": "form-select"}),
            "capacity": forms.NumberInput(attrs={"class": "form-input"}),
            "website": forms.URLInput(attrs={"class": "form-input", "placeholder": "https://"}),
            "amenities": forms.CheckboxSelectMultiple(),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # Pre-populate address fields from existing Address FK
        if self.instance and self.instance.pk and self.instance.address:
            addr = self.instance.address
            self.fields["street"].initial = addr.street
            self.fields["address_city"].initial = addr.city
            self.fields["address_state"].initial = addr.state
            self.fields["zip_code"].initial = addr.zip_code
            # Show the existing pin in the picker.
            self.fields["pin_lat"].initial = addr.latitude
            self.fields["pin_lng"].initial = addr.longitude
            self.fields["pin_manual"].initial = addr.coordinates_manual
        elif self.instance and self.instance.pk:
            # Fallback to legacy city/state fields
            self.fields["address_city"].initial = self.instance.city
            self.fields["address_state"].initial = self.instance.state

    def save(self, commit=True):
        venue = super().save(commit=False)

        # Create or update the Address
        city = self.cleaned_data["address_city"]
        state = self.cleaned_data["address_state"]
        street = self.cleaned_data.get("street", "")
        zip_code = self.cleaned_data.get("zip_code", "")

        pin_lat = self.cleaned_data.get("pin_lat")
        pin_lng = self.cleaned_data.get("pin_lng")
        pin_manual = self.cleaned_data.get("pin_manual")

        if venue.address:
            addr = venue.address
            addr.street = street
            addr.city = city
            addr.state = state
            addr.zip_code = zip_code
        else:
            addr = Address(street=street, city=city, state=state, zip_code=zip_code)

        # A hand-placed pin wins: set the coordinates and the manual flag
        # together so Address.save() keeps them (its clear-on-edit rule
        # skips manual pins) and the daily geocoder never overwrites them.
        if pin_manual and pin_lat is not None and pin_lng is not None:
            addr.latitude = pin_lat
            addr.longitude = pin_lng
            addr.coordinates_manual = True
        addr.save()
        venue.address = addr

        # Keep legacy city/state in sync for queries
        venue.city = city
        venue.state = state

        if commit:
            venue.save()
            self.save_m2m()
        return venue

    def clean_name(self):
        # Used in email subjects, which can't contain line breaks.
        return " ".join(self.cleaned_data["name"].split())

    def clean_description(self):
        value = self.cleaned_data.get("description", "")
        if value:
            if BlockedWord.check_content(value):
                raise forms.ValidationError(
                    "This field contains content that isn't allowed. "
                    "Please review our Code of Conduct."
                )
            value = clean_html(value)
        return value


class WhatsOnNowForm(forms.ModelForm):
    """The short note on a venue's page. An empty message takes it down."""

    MAX_DAYS = 31

    class Meta:
        model = VenueProfile
        fields = ["now_text", "now_until"]
        widgets = {
            "now_text": forms.Textarea(attrs={
                "class": "form-textarea", "rows": 4,
                "placeholder": "e.g., Soup of the day: potato leek. Half-price pie after 3.",
            }),
            "now_until": forms.DateInput(
                format="%Y-%m-%d", attrs={"class": "form-input", "type": "date"}),
        }
        help_texts = {
            "now_text": "Up to 250 characters. Leave it empty to take the note down.",
            "now_until": "The note disappears by itself after this day.",
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # Browsers count a line break as one character but send two.
        self.fields["now_text"].widget.attrs["maxlength"] = 250
        today = timezone.localdate()
        self.last_day = today + timedelta(days=self.MAX_DAYS)
        self.fields["now_until"].widget.attrs.update(
            min=today.isoformat(), max=self.last_day.isoformat())
        if not self.instance.whats_on_now:
            self.initial["now_until"] = today

    def clean_now_text(self):
        value = self.cleaned_data["now_text"]
        if BlockedWord.check_content(value):
            raise forms.ValidationError(
                "This field contains content that isn't allowed. "
                "Please review our Code of Conduct."
            )
        return value

    def clean(self):
        cleaned = super().clean()
        if "now_text" in cleaned and not cleaned["now_text"]:
            cleaned["now_until"] = None
            self.errors.pop("now_until", None)
        elif "now_until" not in self.errors:
            until = cleaned.get("now_until")
            if not until:
                self.add_error("now_until", "Choose the last day to show the note.")
            elif not timezone.localdate() <= until <= self.last_day:
                self.add_error("now_until", f"Choose a day from today to {self.last_day:%B %-d}.")
        return cleaned


class FeaturedItemForm(forms.ModelForm):
    """One item in the Featured section of a venue's page."""

    price_dollars = forms.DecimalField(
        label="Price ($)",
        required=False,
        min_value=Decimal("0.01"),
        max_digits=7,
        decimal_places=2,
        widget=forms.NumberInput(attrs={"class": "form-input", "step": "0.01"}),
        help_text="Leave it empty to show no price.",
    )

    field_order = ["name", "image", "description", "price_dollars", "link", "where", "sort_order"]

    class Meta:
        model = FeaturedItem
        fields = ["name", "image", "description", "link", "where", "sort_order"]
        widgets = {
            "name": forms.TextInput(attrs={"class": "form-input", "placeholder": "e.g., Logo T-shirt"}),
            "image": forms.FileInput(attrs={"accept": "image/*"}),
            "description": forms.Textarea(attrs={"class": "form-textarea", "rows": 2}),
            "link": forms.URLInput(attrs={"class": "form-input", "placeholder": "https://"}),
            "where": forms.TextInput(attrs={"class": "form-input", "placeholder": "e.g., Ask at the bar"}),
            "sort_order": forms.NumberInput(attrs={"class": "form-input w-20"}),
        }
        help_texts = {
            "description": "Up to 200 characters.",
            "link": "Your own shop or website, if it's there.",
            "sort_order": "Lower numbers come first.",
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance.price_cents is not None:
            self.fields["price_dollars"].initial = f"{self.instance.price_cents / 100:.2f}"

    def _clean_text(self, field):
        value = self.cleaned_data[field]
        if BlockedWord.check_content(value):
            raise forms.ValidationError(
                "This field contains content that isn't allowed. "
                "Please review our Code of Conduct."
            )
        return value

    def clean_name(self):
        return self._clean_text("name")

    def clean_description(self):
        return self._clean_text("description")

    def clean_where(self):
        return self._clean_text("where")

    def save(self, commit=True):
        price = self.cleaned_data["price_dollars"]
        self.instance.price_cents = None if price is None else int(price * 100)
        return super().save(commit)


class VenueSocialLinkForm(forms.ModelForm):
    class Meta:
        model = VenueSocialLink
        fields = ["platform", "url", "sort_order"]
        widgets = {
            "platform": forms.Select(attrs={"class": "form-select"}),
            "url": forms.URLInput(attrs={"class": "form-input", "placeholder": "https://"}),
            "sort_order": forms.NumberInput(attrs={"class": "form-input w-20"}),
        }


class VenueContactForm(BlockedWordsMixin, forms.ModelForm):
    no_blocked_words = ("name", "notes")

    class Meta:
        model = VenueContact
        fields = ["contact_type", "method", "value", "name", "is_public", "notes", "sort_order"]
        widgets = {
            "contact_type": forms.Select(attrs={"class": "form-select"}),
            "method": forms.Select(attrs={"class": "form-select"}),
            "value": forms.TextInput(attrs={"class": "form-input", "placeholder": "Email, phone, or URL"}),
            "name": forms.TextInput(attrs={"class": "form-input", "placeholder": "Contact person (optional)"}),
            "notes": forms.TextInput(attrs={"class": "form-input", "placeholder": "e.g., 'Call after 2pm'"}),
            "sort_order": forms.NumberInput(attrs={"class": "form-input w-20"}),
        }
