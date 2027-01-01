from django import forms

from apps.core.forms import BlockedWordsMixin

from .models import CommunityPost


class CommunityPostForm(BlockedWordsMixin, forms.ModelForm):
    no_blocked_words = ("title", "body")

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



class ReplyForm(BlockedWordsMixin, forms.ModelForm):
    no_blocked_words = ("body",)

    class Meta:
        model = CommunityPost
        fields = ["body"]
        widgets = {
            "body": forms.Textarea(attrs={
                "class": "form-textarea", "rows": 3,
                "placeholder": "Write a reply...",
            }),
        }
