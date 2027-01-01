from datetime import timedelta

from django import forms
from django.utils import timezone

from apps.core.forms import BlockedWordsMixin

from .models import Opportunity


class OpportunityForm(BlockedWordsMixin, forms.ModelForm):
    """Short enough to fill in on a phone. Every field but the two links is required."""

    MAX_DAYS = 366

    no_blocked_words = ["title", "organization", "area", "description", "pay", "fee"]

    apply_url = forms.URLField(
        label="Link to apply", required=False, assume_scheme="https", max_length=500,
        # Not type="url": browsers refuse "example.org" there, and we add the https.
        widget=forms.TextInput(attrs={
            "class": "form-input", "inputmode": "url", "autocapitalize": "none",
            "placeholder": "e.g., example.org/apply"}),
        help_text="People apply there, not here.",
    )

    class Meta:
        model = Opportunity
        fields = [
            "kind", "title", "organization", "area", "deadline",
            "pays", "pay", "has_fee", "fee", "description", "apply_url", "apply_email",
        ]
        labels = {
            "kind": "What kind of opportunity is it?",
            "organization": "Who's offering it?",
            "area": "Where is it?",
            "deadline": "Last day to apply",
            "pays": "Does it pay?",
            "pay": "How much, or what else do people get?",
            "has_fee": "Does it cost anything to apply or take part?",
            "fee": "If so, how much?",
            "apply_email": "Or an email address to write to",
        }
        help_texts = {
            "deadline": "It leaves the list by itself after this day. If there's no deadline, choose when to stop showing it.",
            "area": "A town, or \"Anywhere\" if it's online.",
            "apply_email": "Everyone can see this.",
        }
        widgets = {
            "kind": forms.Select(attrs={"class": "form-select"}),
            "title": forms.TextInput(attrs={"class": "form-input", "placeholder": "e.g., Muralist for the Seneca Street wall"}),
            "organization": forms.TextInput(attrs={"class": "form-input"}),
            "area": forms.TextInput(attrs={"class": "form-input", "placeholder": "e.g., Oil City, PA"}),
            "deadline": forms.DateInput(format="%Y-%m-%d", attrs={"class": "form-input", "type": "date"}),
            "pays": forms.Select(attrs={"class": "form-select"}),
            "pay": forms.TextInput(attrs={"class": "form-input", "placeholder": "e.g., $1,500 plus materials"}),
            "has_fee": forms.Select(attrs={"class": "form-select"}),
            "fee": forms.TextInput(attrs={"class": "form-input", "placeholder": "e.g., $20 per entry"}),
            "description": forms.Textarea(attrs={
                "class": "form-textarea", "rows": 6,
                "placeholder": "What is it, who is it for, and what should people send?"}),
            "apply_email": forms.EmailInput(attrs={"class": "form-input"}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        today = timezone.localdate()
        self.last_day = today + timedelta(days=self.MAX_DAYS)
        self.fields["deadline"].widget.attrs.update(
            min=today.isoformat(), max=self.last_day.isoformat())

    def clean_deadline(self):
        deadline = self.cleaned_data["deadline"]
        if deadline < timezone.localdate():
            raise forms.ValidationError("Choose today or a later day.")
        if deadline > self.last_day:
            raise forms.ValidationError("Choose a day within the next year.")
        return deadline

    def clean(self):
        cleaned = super().clean()
        if cleaned.get("pays") == Opportunity.Pays.YES and "pay" not in self.errors and not cleaned.get("pay"):
            self.add_error("pay", "Say what it pays, even if it's a range.")
        if cleaned.get("has_fee") == Opportunity.Fee.YES:
            if "fee" not in self.errors and not cleaned.get("fee"):
                self.add_error("fee", "Say how much it costs.")
        else:
            cleaned["fee"] = ""
        if not {"apply_url", "apply_email"} & set(self.errors):
            if not cleaned.get("apply_url") and not cleaned.get("apply_email"):
                self.add_error("apply_url", "Add a link or an email address, so people can apply.")
        return cleaned
