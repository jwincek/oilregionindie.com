import re

import httpx
from allauth.account.forms import SignupForm
from django import forms
from django.conf import settings
from django.utils.http import url_has_allowed_host_and_scheme

from .models import Feedback, FeedbackTag, ProfileAvailability


class TurnstileSignupForm(SignupForm):
    """
    Extends allauth's SignupForm to add Cloudflare Turnstile validation.
    If TURNSTILE_SECRET_KEY is not configured, the check is skipped
    (so local dev works without keys).
    """

    cf_turnstile_response = forms.CharField(
        widget=forms.HiddenInput(),
        required=False,
    )

    def clean_cf_turnstile_response(self):
        token = self.cleaned_data.get("cf_turnstile_response", "")
        secret = getattr(settings, "TURNSTILE_SECRET_KEY", "")

        # Skip validation if Turnstile isn't configured (local dev)
        if not secret:
            return token

        if not token:
            raise forms.ValidationError(
                "Please complete the security check."
            )

        # Verify the token with Cloudflare. Fail closed on network errors:
        # a Cloudflare outage temporarily blocks signups with a friendly
        # retry message rather than either a 500 or an unprotected form.
        try:
            response = httpx.post(
                "https://challenges.cloudflare.com/turnstile/v0/siteverify",
                data={"secret": secret, "response": token},
                timeout=5,
            )
            result = response.json()
        except (httpx.HTTPError, ValueError):
            raise forms.ValidationError(
                "The security check could not be verified. Please try again."
            )
        if not result.get("success"):
            raise forms.ValidationError(
                "Security check failed. Please try again."
            )

        return token


class ProfileAvailabilityForm(forms.ModelForm):
    class Meta:
        model = ProfileAvailability
        fields = ["availability_type", "is_active", "note"]
        widgets = {
            "availability_type": forms.Select(attrs={"class": "form-select"}),
            "note": forms.TextInput(attrs={
                "class": "form-input",
                "placeholder": 'e.g., "Weekends only", "Open July onward"',
            }),
        }

    def __init__(self, *args, profile_type="creator", profile=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.profile = profile
        from .models import AvailabilityType
        if profile_type == "venue":
            self.fields["availability_type"].queryset = AvailabilityType.for_venues()
        else:
            self.fields["availability_type"].queryset = AvailabilityType.for_creators()

    def clean_availability_type(self):
        kind = self.cleaned_data["availability_type"]
        if self.profile and self.profile.availabilities.filter(
            availability_type=kind,
        ).exclude(pk=self.instance.pk).exists():
            raise forms.ValidationError("This is already on your list. Edit it there instead.")
        return kind


class FeedbackForm(forms.ModelForm):
    """
    Feedback about the site. Only admins read it, so it skips the blocked word
    list: a bug report may need to quote one.
    """

    # Named feedback_type since before this form, in themes' copies too.
    feedback_type = forms.ChoiceField(
        label="What kind of feedback?", choices=Feedback.Kind.choices, required=False,
    )

    class Meta:
        model = Feedback
        fields = ["body", "tags", "email", "page_url", "window_size"]
        labels = {
            "body": "What were you trying to do, and what happened?",
            "tags": "What is it about? (optional)",
            "email": "Email (optional)",
        }
        widgets = {
            "body": forms.Textarea(attrs={"rows": 4, "class": "form-textarea w-full text-sm rounded-md border-ink-400"}),
            "tags": forms.CheckboxSelectMultiple(),
            "email": forms.EmailInput(attrs={
                "class": "form-input w-full text-sm rounded-md border-ink-400",
                "placeholder": "So we can follow up if needed",
            }),
        }
        error_messages = {"body": {"required": "Please describe your feedback."}}

    def __init__(self, *args, user=None, **kwargs):
        # Its own ids, because it opens on pages that have other forms.
        kwargs.setdefault("auto_id", "feedback_%s")
        super().__init__(*args, **kwargs)
        self.fields["feedback_type"].widget.attrs["class"] = "form-select w-full text-sm rounded-md border-ink-400"
        self.fields["tags"].queryset = FeedbackTag.objects.filter(show_on_form=True)
        if user is not None and user.is_authenticated:
            del self.fields["email"]
        # Filled in by the page, not the person: a bad value must not stop them.
        for name in ("page_url", "window_size"):
            self.fields[name] = forms.CharField(required=False)

    def clean_page_url(self):
        # Admins will click this, so keep only paths on this site.
        path = self.cleaned_data["page_url"]
        if path.startswith("/") and url_has_allowed_host_and_scheme(path, allowed_hosts=None):
            return path[:500]
        return ""

    def clean_window_size(self):
        size = self.cleaned_data["window_size"]
        return size if re.fullmatch(r"\d{1,5}x\d{1,5}", size) else ""


def first_error(form):
    """One error from an invalid form, for a view that redirects with a message."""
    return next(iter(form.errors.values()))[0]
