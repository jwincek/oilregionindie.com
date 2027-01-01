"""Showing the bios and descriptions people write."""

import html
import re

from django import template
from django.utils.html import urlize
from django.utils.safestring import mark_safe

register = template.Library()

PARAGRAPHS = re.compile(r"<(p|br)\b", re.I)
BLOCKS = re.compile(r"<(ul|ol|li|h[1-6]|blockquote|div)\b", re.I)

# A whole link, or any other tag. What's between them is text.
MARKUP = re.compile(r"(<a\b.*?</a\s*>|<[^>]*>)", re.I | re.S)


def _link_addresses(text):
    """Make web addresses in cleaned HTML clickable, leaving its own links alone."""
    parts = MARKUP.split(text)
    for i in range(0, len(parts), 2):  # every second part is markup
        if "." in parts[i]:
            # Cleaned text has "&amp;" for "&". urlize escapes it again.
            parts[i] = urlize(html.unescape(parts[i]), nofollow=True, autoescape=True)
    return "".join(parts)


@register.filter
def user_html(value):
    """
    Print text that a form has already cleaned with clean_html, keeping its line
    breaks and making web addresses clickable.

    Most people type plain text into these fields: a blank line starts a new
    paragraph. Anyone who writes their own <p> or <br> tags gets just those.
    This doesn't clean anything, so never use it on text that hasn't been.
    """
    text = str(value or "").replace("\r\n", "\n").strip()
    if not PARAGRAPHS.search(text):
        parts = re.split(r"\n\s*\n", text)
        text = "\n".join(
            part if BLOCKS.search(part) else "<p>" + part.replace("\n", "<br>") + "</p>"
            for part in parts if part
        )
    return mark_safe(_link_addresses(text))
