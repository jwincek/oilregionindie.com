"""
Names people choose, and who may use them.

Anything public can carry a name: an account, a creator or venue page, a
performer or place typed into an event. These helpers decide when two names
are the same, and keep one person from passing as another.
"""

import html
import re
import unicodedata

from django.conf import settings

from .profile_types import all_profile_types
from .site_url import site_url

# Characters that show nothing, or that make the text after them run backwards.
# Joiners (200C, 200D) stay: some languages and many emoji need them.
INVISIBLE = {
    0x00AD, 0x115F, 0x1160, 0x180E, 0x200B, 0x2060, 0x2800, 0x3164, 0xFEFF, 0xFFA0,
    *range(0x202A, 0x202F), *range(0x2066, 0x206A),
    *(c for c in range(0x20) if chr(c) not in "\t\n\r"), *range(0x7F, 0xA0),
}
_REMOVE = dict.fromkeys(INVISIBLE)
_ENTITY = re.compile(r"&#?\w{2,24};")

# Refused anywhere in a name, and refused when a name has nothing else in it.
OFFICIAL = {"admin", "admins", "administrator", "moderator", "moderators", "webmaster"}
OFFICIAL_ALONE = OFFICIAL | {
    "contact", "help", "helpdesk", "hub", "info", "mod", "mods", "official", "root", "security",
    "site", "staff", "support", "system", "team", "the",
}


def remove_invisible(text, is_html=False):
    """The text without invisible characters, or "" if nothing would show."""
    text = text.translate(_REMOVE)
    if is_html:  # "&#8203;" would become one in the browser
        text = _ENTITY.sub(
            lambda m: "" if len(c := html.unescape(m[0])) == 1 and ord(c) in INVISIBLE else m[0], text)
    shows = any(unicodedata.category(c)[0] not in "CZ" for c in text)
    return text if shows else ""


def name_key(name):
    """Only the letters and numbers, so "The Band." and "the  band" count as the same name."""
    name = unicodedata.normalize("NFKC", remove_invisible(name)).casefold()
    return "".join(c for c in name if c.isalnum())


def sounds_official(name):
    """Would people take this for someone who runs the site?"""
    site = name_key(settings.WAGTAIL_SITE_NAME)
    key = name_key(name)
    if key == site or (len(site) >= 8 and site in key):
        return True
    words = [word.rstrip("0123456789") for word in re.findall(r"[^\W_]+", name.casefold())]
    words = [word for word in words if word]
    return bool(words) and (
        any(word in OFFICIAL for word in words) or all(word in OFFICIAL_ALONE for word in words)
        or key.rstrip("0123456789") in {a + b for a in OFFICIAL_ALONE for b in OFFICIAL_ALONE}
    )


def pages_named(name, statuses=("published",), kinds=None):
    """Creator and venue pages with this name, or only those of ``kinds``."""
    key, pages = name_key(name), []
    if not key:
        return pages
    for kind in all_profile_types():
        if kinds and kind.key not in kinds:
            continue
        rows = kind.model.objects.filter(publish_status__in=statuses)
        same = [pk for pk, other in rows.values_list("pk", kind.name_field).iterator() if name_key(other) == key]
        pages += rows.filter(pk__in=same)
    return pages


def problem_with(name, user=None):
    """
    Why this can't be a member's public name, or "". ``user`` is the member, or
    None for somebody signing up with it as a username. A username can match a
    page, because that may be the band coming to claim it: see report_page_name().
    """
    from .models import UserProfile

    shown = name if user else name.split("@")[0]  # as get_display_name() shows a username
    key = name_key(shown)
    if not key:
        return "Use at least one letter or number."
    if not (user and user.is_staff) and sounds_official(shown):
        return "This sounds like someone who runs the site. Please choose another."
    members = UserProfile.objects.exclude(user=user) if user else UserProfile.objects.all()
    if any(
        key in (name_key(display_name), name_key(username.split("@")[0]))
        for display_name, username in members.values_list("display_name", "user__username").iterator()
    ):
        return "Someone else goes by this name. Please add something to tell you apart."
    pages = pages_named(shown) if user else []
    if pages and not any(page.can_be_edited_by(user) for page in pages):
        return (
            "There's already a creator or venue page with this name. If it's yours, use the account that runs it, "
            "or open the page and ask to claim it. If not, please add something to tell you apart.")
    return ""


def report_page_name(user):
    """Tell the admins about a new member whose username is the name of a public page."""
    from .word_filter import report_to_admins

    pages = pages_named(user.username.split("@")[0])
    if not pages:
        return
    found = "\n".join(
        f"- {page} ({'run by another account' if page.user_id else 'not claimed yet'}): {site_url(page.get_absolute_url())}"
        for page in pages
    )
    report_to_admins(
        "user", user.pk, pages[0].get_absolute_url(),
        reason=f"[SAME NAME AS A PAGE] New username: {user.username}\n\n{found}",
        message=(
            f"Somebody joined with the username {user.username}, which is the name of a public page:\n{found}\n\n"
            "They may be part of it. A page that isn't claimed yet has a link to ask for it. "
            "If they're pretending, suspend the account."
        ),
    )
