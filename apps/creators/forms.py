from django import forms

from apps.core.forms import BlockedWordsMixin
from apps.core.image_utils import check_image_size
from apps.core.models import BlockedWord
from apps.core.rich_text import RichTextarea, clean_html

from .embeds import EMBED_SITE_NAMES, clean_embed
from .models import CreatorMembership, CreatorProfile, CreatorSocialLink, MediaItem, Skill, media_type_for


class GroupedSkillWidget(forms.CheckboxSelectMultiple):
    """
    Renders skills grouped by discipline for easier selection.
    Uses the standard CheckboxSelectMultiple but the template can
    access skill.discipline for grouping.
    """
    pass


class CreatorProfileForm(BlockedWordsMixin, forms.ModelForm):
    no_blocked_words = ("display_name", "location", "home_region")

    skills = forms.ModelMultipleChoiceField(
        queryset=Skill.objects.select_related("discipline").order_by("discipline__name", "name"),
        widget=forms.CheckboxSelectMultiple(),
        required=False,
        help_text="Select your specific skills. Disciplines will be set automatically based on your choices.",
    )

    class Meta:
        model = CreatorProfile
        fields = [
            "display_name",
            "profile_type",
            "bio",
            "skills",
            "disciplines",
            "genres",
            "other_skills",
            "other_genres",
            "location",
            "home_region",
            "booking_email",
            "website",
            "profile_image",
            "header_image",
        ]
        widgets = {
            "display_name": forms.TextInput(attrs={"class": "form-input", "placeholder": "Your name, band name, or collective name"}),
            "profile_type": forms.RadioSelect(),
            "bio": RichTextarea(attrs={"class": "form-textarea", "rows": 6}),
            "disciplines": forms.CheckboxSelectMultiple(),
            "genres": forms.CheckboxSelectMultiple(),
            "other_skills": forms.TextInput(attrs={"class": "form-input", "placeholder": "e.g., Glassblowing, Circuit Bending"}),
            "other_genres": forms.TextInput(attrs={"class": "form-input", "placeholder": "e.g., Shoegaze, Noise"}),
            "location": forms.TextInput(attrs={"class": "form-input", "placeholder": "Where you are now"}),
            "home_region": forms.TextInput(attrs={"class": "form-input", "placeholder": "Where you're from"}),
            "booking_email": forms.EmailInput(attrs={"class": "form-input", "placeholder": "Booking contact email (optional)"}),
            "website": forms.URLInput(attrs={"class": "form-input", "placeholder": "https://"}),
        }
        help_texts = {
            "disciplines": "Auto-filled from skills, but you can add more if needed.",
        }

    def __init__(self, *args, owner=None, **kwargs):
        super().__init__(*args, **kwargs)
        # An account has one personal profile. Its other pages are for groups.
        owner = owner or self.instance.user
        types = CreatorProfile.ProfileType
        self.only_groups = owner is not None and CreatorProfile.objects.filter(
            user=owner, profile_type=types.INDIVIDUAL,
        ).exclude(pk=self.instance.pk).exists()
        if self.only_groups:
            field = self.fields["profile_type"]
            field.choices = [c for c in types.choices if c[0] != types.INDIVIDUAL]
            field.error_messages["invalid_choice"] = (
                "An account can have one personal profile, so this page has to be "
                "for a band or a collective."
            )
            if self.instance._state.adding:
                self.initial["profile_type"] = types.BAND

    def _check_blocked_words(self, field_name):
        value = self.cleaned_data.get(field_name, "")
        if value and BlockedWord.check_content(value):
            raise forms.ValidationError(
                "This field contains content that isn't allowed. "
                "Please review our Code of Conduct."
            )
        return value

    def clean_display_name(self):
        # Used in email subjects, which can't contain line breaks.
        return " ".join(self.cleaned_data["display_name"].split())

    def clean_other_skills(self):
        return self._check_blocked_words("other_skills")

    def clean_other_genres(self):
        return self._check_blocked_words("other_genres")

    def clean_bio(self):
        value = self._check_blocked_words("bio")
        if value:
            value = clean_html(value)
        return value

    def save(self, commit=True):
        profile = super().save(commit=commit)
        if commit:
            # After saving m2m relations, sync disciplines from skills
            profile.sync_disciplines_from_skills()
        return profile


class MediaItemForm(BlockedWordsMixin, forms.ModelForm):
    no_blocked_words = ("title", "description")

    embed_code = forms.CharField(
        required=False,
        widget=forms.Textarea(attrs={
            "class": "form-textarea",
            "rows": 4,
            "placeholder": 'Paste embed code here (e.g., Bandcamp\'s <iframe> code from Share/Embed)',
        }),
        help_text=(
            "For providers that don't support automatic embedding (like Bandcamp), "
            "paste the embed code directly. Use the Share/Embed button on the provider's site. "
            "If you provide both a URL and an embed code, the embed code takes priority."
        ),
    )

    class Meta:
        model = MediaItem
        fields = [
            "title",
            "media_type",
            "file",
            "embed_url",
            "embed_code",
            "thumbnail",
            "description",
            "sort_order",
            "is_featured",
        ]
        widgets = {
            "title": forms.TextInput(attrs={"class": "form-input"}),
            "media_type": forms.Select(attrs={"class": "form-select"}),
            "embed_url": forms.URLInput(attrs={
                "class": "form-input",
                "placeholder": "YouTube, SoundCloud, or Vimeo URL (auto-embeds)",
            }),
            "description": forms.Textarea(attrs={"class": "form-textarea", "rows": 3}),
            "sort_order": forms.NumberInput(attrs={"class": "form-input w-20"}),
        }
        help_texts = {
            "embed_url": "Works automatically with YouTube, SoundCloud, Vimeo, and other oEmbed providers.",
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # Pre-populate embed_code from existing embed_html if editing
        if self.instance and self.instance.pk and self.instance.embed_html:
            # Only show if it wasn't auto-fetched (heuristic: if there's no embed_url,
            # or the embed_html doesn't look like it was from oEmbed)
            if not self.instance.embed_url:
                self.fields["embed_code"].initial = self.instance.embed_html

    def clean_file(self):
        file = self.cleaned_data.get("file")
        if "file" in self.changed_data and file and media_type_for(file.name) == MediaItem.MediaType.IMAGE:
            check_image_size(file)
        return file

    def clean_embed_code(self):
        """Keep only a plain player from an approved site."""
        code = self.cleaned_data.get("embed_code", "").strip()
        if not code:
            return ""
        player = clean_embed(code)
        if not player:
            raise forms.ValidationError(
                "Embed code must contain an <iframe> from "
                f"{EMBED_SITE_NAMES}. For any other site, add its link as "
                "the Embed URL instead."
            )
        return player

    def save(self, commit=True):
        item = super().save(commit=False)
        embed_code = self.cleaned_data.get("embed_code", "")
        if embed_code:
            # Direct embed code takes priority over oEmbed fetch
            item.embed_html = embed_code
        if commit:
            item.save()
        return item


class CreatorMembershipForm(BlockedWordsMixin, forms.ModelForm):
    no_blocked_words = ("guest_name", "role")

    class Meta:
        model = CreatorMembership
        fields = ["member", "guest_name", "guest_email", "role", "is_active", "sort_order"]
        widgets = {
            "member": forms.Select(attrs={"class": "form-select"}),
            "guest_name": forms.TextInput(attrs={"class": "form-input", "placeholder": "e.g., a member without a hub account"}),
            "guest_email": forms.EmailInput(attrs={"class": "form-input", "placeholder": "optional — for claiming later"}),
            "role": forms.TextInput(attrs={"class": "form-input", "placeholder": "e.g., Guitar, Vocals, Visual Director"}),
            "sort_order": forms.NumberInput(attrs={"class": "form-input w-20"}),
        }

    def clean(self):
        cleaned = super().clean()
        member = cleaned.get("member")
        guest = (cleaned.get("guest_name") or "").strip()
        if member and guest:
            raise forms.ValidationError(
                "Pick a member from the hub or enter a guest name — not both."
            )
        if not member and not guest and "guest_name" not in self.errors:
            raise forms.ValidationError(
                "Select a member, or enter their name as a guest."
            )
        cleaned["guest_name"] = guest
        return cleaned


class CreatorSocialLinkForm(forms.ModelForm):
    class Meta:
        model = CreatorSocialLink
        fields = ["platform", "url", "sort_order"]
        widgets = {
            "platform": forms.Select(attrs={"class": "form-select"}),
            "url": forms.URLInput(attrs={"class": "form-input", "placeholder": "https://"}),
            "sort_order": forms.NumberInput(attrs={"class": "form-input w-20"}),
        }
