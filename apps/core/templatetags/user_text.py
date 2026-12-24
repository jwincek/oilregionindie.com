"""Showing the bios and descriptions people write."""

import re

from django import template
from django.utils.safestring import mark_safe

register = template.Library()

PARAGRAPHS = re.compile(r"<(p|br)\b", re.I)
BLOCKS = re.compile(r"<(ul|ol|li|h[1-6]|blockquote|div)\b", re.I)


@register.filter
def user_html(value):
    """
    Print text that a form has already cleaned with clean_html, keeping its line breaks.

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
    return mark_safe(text)
