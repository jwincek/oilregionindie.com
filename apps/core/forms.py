import re
import unicodedata

import httpx
from allauth.account.forms import SignupForm
from django import forms
from django.conf import settings
from django.utils.http import url_has_allowed_host_and_scheme

from . import word_filter
from .models import BlockedWord, Feedback, FeedbackTag, ProfileAvailability, UserProfile
from .profile_types import all_profile_types
from .rich_text import MAX_TEXT, RichTextarea, check_length, clean_html, plain_text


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


class BlockedWordsMixin:
    """
    Checks the words, and the length, of the plain text fields named in
    no_blocked_words and of every RichTextarea, whose HTML it also cleans.
    List it before the form class.

    Some words are refused. Others are allowed but reported to the admins once
    the object is saved (see word_filter.py), unless the text is private.
    """

    no_blocked_words = ()
    private_text = False

    def clean(self):
        cleaned = super().clean()
        words, to_review, excerpts = BlockedWord.active(), set(), []
        rich = [name for name, field in self.fields.items() if isinstance(field.widget, RichTextarea)]
        for name in (*self.no_blocked_words, *rich):
            text = self.cleaned_data.get(name)
            if not text:
                continue
            try:
                check_length(text)
                found = self._find(text, words, name in rich)
                BlockedWord.refuse(found)
                if name in rich:
                    self.cleaned_data[name] = clean_html(text)
            except forms.ValidationError as error:
                self.add_error(name, error)
                continue
            if found:
                # Don't report a word again each time something else is edited.
                before = {word for word, part in self._find(self.initial.get(name), words, name in rich)}
                new = {word.word for word, part in found if word not in before}
                if new:
                    to_review |= new
                    excerpts.append(plain_text(text) if name in rich else text)
        if to_review and not self.private_text:
            self.instance._words_to_review = (to_review, "\n\n".join(excerpts))
        return cleaned

    @staticmethod
    def _find(text, words, is_rich):
        text = str(text or "")
        if is_rich:  # as readers see it, and as written, for the links
            text = f"{plain_text(text)}\n{text}"
        return BlockedWord.find_in(text, words)


def name_key(name):
    """Only the letters and numbers, so "The Band." and "the  band" count as the same name."""
    return "".join(c for c in unicodedata.normalize("NFKC", name).casefold() if c.isalnum())


class PreferencesForm(BlockedWordsMixin, forms.ModelForm):
    no_blocked_words = ("display_name",)

    display_name = forms.CharField(
        label="Display name", max_length=60, required=False,
        widget=forms.TextInput(attrs={"class": "form-input", "autocomplete": "nickname"}),
    )

    class Meta:
        model = UserProfile
        fields = ["display_name", "email_digest", "shows_mature"]

    def clean_display_name(self):
        # Invisible characters could make two names look the same.
        name = unicodedata.normalize("NFC", self.cleaned_data["display_name"])
        name = "".join(c for c in name if unicodedata.category(c) not in ("Cf", "Cc", "Co", "Cn"))
        name = " ".join(name.split())
        if not name:
            if self.cleaned_data["display_name"]:
                raise forms.ValidationError("Use at least one letter or number.")
            return ""
        if name == self.initial.get("display_name"):
            return name
        if not any(c.isalnum() for c in name):
            raise forms.ValidationError("Use at least one letter or number.")
        if re.search(r"\S@\S+\.\S", name):
            raise forms.ValidationError("This name is public, so please don't use an email address.")
        if self._belongs_to_someone_else(name):
            raise forms.ValidationError(
                "Someone else goes by this name. Please add something to tell you apart.")
        if self._belongs_to_another_page(name):
            raise forms.ValidationError(
                "There's already a creator or venue page with this name. If it's yours, use the account that runs it, "
                "or open the page and ask to claim it. If not, please add something to tell you apart.")
        return name

    def _belongs_to_someone_else(self, name):
        key = name_key(name)
        if key == name_key(settings.WAGTAIL_SITE_NAME):
            return True
        others = UserProfile.objects.exclude(pk=self.instance.pk).values_list("display_name", "user__username")
        return any(
            key in (name_key(display_name), name_key(username.split("@")[0]))  # as get_display_name() shows it
            for display_name, username in others.iterator()
        )

    def _belongs_to_another_page(self, name):
        """A public page's name can be used only by the people who run a page with that name."""
        key, pages = name_key(name), []
        for kind in all_profile_types():
            public = kind.model.objects.filter(publish_status="published")
            same = [pk for pk, other in public.values_list("pk", kind.name_field).iterator() if name_key(other) == key]
            pages += public.filter(pk__in=same)
        return bool(pages) and not any(page.can_be_edited_by(self.instance.user) for page in pages)


class ManagerInviteForm(forms.Form):
    email = forms.EmailField(
        label="Their email address",
        widget=forms.EmailInput(attrs={"class": "form-input", "autocomplete": "off"}),
    )

    def __init__(self, *args, page=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.page = page

    def clean_email(self):
        from .manager_invitations import problem_with

        email = self.cleaned_data["email"].lower()
        problem = problem_with(self.page, email)
        if problem:
            raise forms.ValidationError(problem)
        return email


class ProfileAvailabilityForm(BlockedWordsMixin, forms.ModelForm):
    no_blocked_words = ("note",)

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


class TakedownForm(forms.Form):
    """
    Ask for something to be taken down, without an account. It collects what
    the Take It Down Act (intimate images) and the DMCA (copyright) say a
    request must contain. Only admins read it, so it skips the blocked word
    list: a request may need to quote what it is about.
    """

    INTIMATE, COPYRIGHT = "intimate", "copyright"
    KINDS = [
        (INTIMATE, "An intimate image or video shared without consent, real or AI-made"),
        (COPYRIGHT, "My work, used without permission (copyright)"),
        ("private", "My private information"),
        ("other", "Something else that is harmful or illegal"),
    ]
    TEXT = "form-input w-full text-sm rounded-md border-ink-400"

    kind = forms.ChoiceField(
        label="What is it?", choices=KINDS, widget=forms.RadioSelect,
        error_messages={"required": "Please choose what this is about."},
    )
    location = forms.CharField(
        label="Where is it?", max_length=2000,
        help_text="The address of each page it's on, copied from your browser.",
        widget=forms.Textarea(attrs={"rows": 2, "class": "form-textarea w-full text-sm rounded-md border-ink-400"}),
        error_messages={"required": "Please tell us which page it's on."},
    )
    details = forms.CharField(
        label="What should we remove, and why?", max_length=5000,
        help_text="Describe it well enough for us to find it. Please don't send us a copy. "
                  "For copyright, also say what your original work is.",
        widget=forms.Textarea(attrs={"rows": 5, "class": "form-textarea w-full text-sm rounded-md border-ink-400"}),
        error_messages={"required": "Please describe what to remove."},
    )
    name = forms.CharField(
        label="Your full name", max_length=200, required=False,
        help_text="Needed for intimate images and copyright, where it counts as your signature.",
        widget=forms.TextInput(attrs={"class": TEXT, "autocomplete": "name"}),
    )
    email = forms.EmailField(
        label="Your email", required=False,
        help_text="Needed for intimate images and copyright. We'll only use it for this request.",
        widget=forms.EmailInput(attrs={"class": TEXT, "autocomplete": "email"}),
    )
    good_faith = forms.BooleanField(
        label="I believe in good faith that this was shared without the consent or permission "
              "it needed, and what I've written is accurate.",
        required=False,
    )
    authorized = forms.BooleanField(
        label="For copyright: under penalty of perjury, I own this work or am authorized to act for its owner.",
        required=False,
    )

    def clean(self):
        data = super().clean()
        kind = data.get("kind")
        if kind in (self.INTIMATE, self.COPYRIGHT):
            for field, message in (
                ("name", "Please give your full name, which counts as your signature."),
                ("email", "Please give an email address so we can reply."),
                ("good_faith", "Please confirm this statement."),
            ):
                if not data.get(field) and field not in self.errors:
                    self.add_error(field, message)
        if kind == self.COPYRIGHT and not data.get("authorized"):
            self.add_error("authorized", "Please confirm this statement.")
        return data


def first_error(form):
    """One error from an invalid form, for a view that redirects with a message."""
    return next(iter(form.errors.values()))[0]


class BlockedWordToolsForm(forms.Form):
    """For admins: try out text against the word list, or add many words."""

    words = forms.CharField(
        label="New words", required=False, max_length=200_000,
        widget=forms.Textarea(attrs={"rows": 8, "style": "width: 100%; max-width: 40rem; box-sizing: border-box"}),
        help_text="One word or phrase on each line.",
    )
    action = forms.ChoiceField(
        label="When somebody writes one", choices=BlockedWord.Action.choices,
        initial=BlockedWord.Action.REVIEW, widget=forms.RadioSelect,
    )
    sample = forms.CharField(
        label="Text to try", required=False, max_length=MAX_TEXT,
        widget=forms.Textarea(attrs={"rows": 4, "style": "width: 100%; max-width: 40rem; box-sizing: border-box"}),
        help_text="Checked against the list, and the new words above. Nothing is saved.",
    )

    def clean_words(self):
        # {lower case: as typed}, so that each is added once
        words = {w.lower(): w for w in map(str.strip, self.cleaned_data["words"].splitlines()) if w}
        bad = [w for w in words.values() if len(w) > 100 or not word_filter.usable(w)]
        if bad:
            raise forms.ValidationError(
                "Each line needs two or more letters or numbers, and at most 100 characters. Check: "
                + ", ".join(w[:40] for w in bad[:10]))
        if len(words) > 2000:
            raise forms.ValidationError("Please add at most 2,000 at a time.")
        return words

    def clean(self):
        cleaned = super().clean()
        if "add" in self.data and "words" in cleaned and not cleaned["words"]:
            self.add_error("words", "Type at least one word to add.")
        if "add" not in self.data and "sample" in cleaned and not cleaned["sample"]:
            self.add_error("sample", "Type some text to try.")
        return cleaned

    def _new_words(self):
        known = {w.lower() for w in BlockedWord.objects.values_list("word", flat=True)}
        return [BlockedWord(word=w, action=self.cleaned_data["action"])
                for lower, w in self.cleaned_data["words"].items() if lower not in known]

    def try_out(self):
        return BlockedWord.find_in(self.cleaned_data["sample"], [*BlockedWord.active(), *self._new_words()])

    def add(self):
        new = BlockedWord.objects.bulk_create(self._new_words())
        return len(new), len(self.cleaned_data["words"]) - len(new)
