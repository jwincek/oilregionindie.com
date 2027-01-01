from django import forms

from apps.core.models import BlockedWord
from apps.core.rich_text import check_length

from .models import CommunityPost


class CommunityPostForm(forms.ModelForm):
    class Meta:
        model = CommunityPost
        fields = ["title", "body", "post_type", "tags"]
        widgets = {
            "title": forms.TextInput(attrs={
                "class": "form-input",
                "placeholder": "Post title (optional for discussions)",
            }),
            "body": forms.Textarea(attrs={
                "class": "form-textarea", "rows": 6,
                "placeholder": "What's on your mind?",
            }),
            "post_type": forms.Select(attrs={"class": "form-select"}),
            "tags": forms.CheckboxSelectMultiple(),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # Opportunities have their own board now. Older posts keep their label.
        old = CommunityPost.PostType.OPPORTUNITY
        if self.instance.post_type != old:
            self.fields["post_type"].choices = [
                choice for choice in self.fields["post_type"].choices if choice[0] != old]

    def clean_title(self):
        title = self.cleaned_data.get("title", "")
        if BlockedWord.check_content(title):
            raise forms.ValidationError(
                "Your title contains content that isn't allowed. "
                "Please review our Code of Conduct."
            )
        return title

    def clean_body(self):
        body = self.cleaned_data.get("body", "")
        check_length(body)
        blocked = BlockedWord.check_content(body)
        if blocked:
            raise forms.ValidationError(
                "Your post contains content that isn't allowed. "
                "Please review our Code of Conduct."
            )
        return body


class ReplyForm(forms.ModelForm):
    class Meta:
        model = CommunityPost
        fields = ["body"]
        widgets = {
            "body": forms.Textarea(attrs={
                "class": "form-textarea", "rows": 3,
                "placeholder": "Write a reply...",
            }),
        }

    def clean_body(self):
        body = self.cleaned_data.get("body", "")
        check_length(body)
        blocked = BlockedWord.check_content(body)
        if blocked:
            raise forms.ValidationError(
                "Your reply contains content that isn't allowed. "
                "Please review our Code of Conduct."
            )
        return body
