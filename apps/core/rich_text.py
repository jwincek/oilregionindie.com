"""
The bios and descriptions people write: a little HTML, or just plain text.

They are stored as cleaned HTML, so an ampersand is stored as "&amp;". These
helpers clean the text, and turn it back wherever it isn't shown as HTML.
"""

import html
import re

import bleach
from django import forms
from django.db.models import Q
from django.utils.html import strip_tags

ALLOWED_TAGS = ["p", "br", "strong", "b", "em", "i", "a", "ul", "ol", "li", "h2", "h3", "h4"]
ALLOWED_ATTRS = {"a": ["href", "title", "target", "rel"]}

LINE_ENDS = re.compile(r"<br\s*/?>|</(?:li|h[1-6])>", re.I)
# Cleaning takes far longer as text and markup grow, and it runs while someone
# waits. These limits are well above any real bio or description.
MAX_TEXT = 20_000
MAX_MARKUP = 1_000

PARAGRAPH_ENDS = re.compile(r"</(?:p|ul|ol)>", re.I)


def check_length(text):
    """Refuse text too long to handle quickly. Forms call this."""
    if len(text or "") > MAX_TEXT:
        raise forms.ValidationError(
            f"This is too long. Please keep it under {MAX_TEXT:,} characters."
        )


def clean_html(text):
    """Make text safe to print as HTML. Forms call this before saving."""
    check_length(text)
    if text.count("<") > MAX_MARKUP:
        raise forms.ValidationError(
            "This has too much formatting. Please simplify it, or paste it as plain text."
        )
    return _clean(text)


def _clean(text):
    return bleach.clean(text, tags=ALLOWED_TAGS, attributes=ALLOWED_ATTRS, strip=True)


def editable(text):
    """
    Stored text as its author typed it: "Rock & Roll", not "Rock &amp; Roll".

    If saving that again would change the text, the codes matter (someone
    showing readers how to write "&lt;p&gt;", say), so it is left as stored.
    """
    text = str(text)
    typed = text.replace("&lt;", "<").replace("&gt;", ">").replace("&amp;", "&")
    if len(text) > MAX_TEXT or typed.count("<") > MAX_MARKUP:
        return text  # a form refused it, and is showing it again
    return typed if _clean(typed) == _clean(text) else text


def plain_text(text):
    """Stored text without any HTML, for calendars, search engines, and emails."""
    text = str(text or "").replace("\r\n", "\n").replace("\r", "\n")
    text = PARAGRAPH_ENDS.sub("\n\n", LINE_ENDS.sub("\n", text))
    text = html.unescape(strip_tags(text))
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def text_contains(field, query):
    """A filter for stored text containing ``query``, as typed or as stored."""
    found = Q(**{f"{field}__icontains": query})
    stored = html.escape(query, quote=False)
    if stored != query:
        found |= Q(**{f"{field}__icontains": stored})
    return found


class RichTextarea(forms.Textarea):
    """A text box for these fields that shows people what they typed."""

    def format_value(self, value):
        value = super().format_value(value)
        return value if value is None else editable(value)
