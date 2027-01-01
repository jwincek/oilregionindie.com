"""
How blocked words are found, and how the admins hear about the ones that only
need a look. The words themselves are BlockedWord rows.

Catch the usual ways around a word list without refusing innocent text: "455
Main Street" and "he'll" aren't swearing. It's still a speed bump, not a
guarantee. Reports from members are the real backstop.
"""

import re
import unicodedata
from functools import lru_cache, partial

from django.db import transaction
from django.urls import reverse

from .mail import mail_site_admins
from .site_url import site_url
from .throttle import too_many_attempts

# What people type instead of a letter. Each belongs to one letter only: if "1"
# could also be an "l", some text would take seconds to check.
STAND_INS = {"a": "4@", "e": "3", "i": "1!", "o": "0", "s": "5$", "t": "7"}
AS_LETTERS = str.maketrans({"0": "o", "1": "i", "3": "e", "4": "a", "5": "s", "7": "t", "@": "a", "$": "s", "!": "i"})
# Cyrillic letters that look like Latin ones.
LOOKALIKES = str.maketrans("\u0430\u0435\u043e\u0440\u0441\u0443\u0445\u0456\u0455\u0458", "aeopcyxisj")
# Marks people put inside a word. No spaces or apostrophes, or "he'll" would
# match. No stand-ins either: a character that fits two parts of a pattern
# makes it very slow on some text.
INSIDE = r"[-._*~+=/\\,:;#^&()\[\]]{0,3}"
BETWEEN_WORDS = r"[^a-z0-9@$!]{0,5}"
LONGEST_RUN = 10  # without a limit, a page of one letter takes seconds

EMAILS_PER_HOUR = 10


def simplify(text):
    """Lower case, without accents, invisible characters, or lookalike letters."""
    text = unicodedata.normalize("NFKD", text).lower().translate(LOOKALIKES)
    return "".join(c for c in text if unicodedata.category(c) not in ("Mn", "Cf"))


def _letter(char):
    return f"[{re.escape(char + STAND_INS.get(char, ''))}]"


def _word_pattern(word):
    """Each letter as often as it is in the word, or stretched to three or more."""
    parts = []
    for run in re.finditer(r"(.)\1*", word):
        one, count = _letter(run[1]), len(run[0])
        again = f"(?:{INSIDE}{one})"
        parts.append(f"{one}(?:{again}{{2,{LONGEST_RUN}}})?" if count == 1
                     else f"{one}{again}{{{count - 1},{LONGEST_RUN + count}}}")
    plural = "(?:s|es)?"
    if word.endswith("y"):
        plural = "s?|" + INSIDE.join(parts[:-1]) + "ies"
    return f"(?:{INSIDE.join(parts)}{plural})"


@lru_cache(maxsize=5000)
def _pattern(word):
    """The pattern for a word or phrase, or None if there is nothing to look for."""
    word = simplify(word)
    if re.search("[a-z]", word):
        word = word.translate(AS_LETTERS)
    words = re.findall(r"[^\W_]+", word)
    if len("".join(words)) < 2:
        return None
    pattern = BETWEEN_WORDS.join(_word_pattern(w) for w in words)
    if len(words) == 1 and len(word) > 2:  # "s p e l l e d  o u t"
        pattern += "|" + r"[\s._*-]{1,3}".join(re.escape(c) for c in words[0])
    return re.compile(rf"(?<![^\W_])(?:{pattern})(?![^\W_])")


def usable(word):
    return _pattern(word) is not None


def find(text, word):
    """The part of already simplified ``text`` that matches, or an empty string."""
    pattern = _pattern(word)
    if pattern is None:
        return ""
    has_letters = re.search(r"[^\W\d_]", word)
    for match in pattern.finditer(text):
        # "455" and "45-S" are addresses, whatever they look like.
        if has_letters and match[0][0].isdigit() and sum(c.isalpha() for c in match[0]) < 2:
            continue
        return match[0]
    return ""


# ---------------------------------------------------------------------------
# Words that are allowed, but that the admins want to know about
# ---------------------------------------------------------------------------

CONTENT_TYPES = {
    "event": "event", "product": "product", "productgroup": "product",
    "endorsement": "endorsement", "opportunity": "opportunity",
}


def _describe(saved):
    """What a report about ``saved`` should point to: (type, pk, address)."""
    if hasattr(saved, "get_absolute_url"):
        page = saved
    else:  # part of a page, such as a lineup slot or a photo
        names = ("event", "product", "group", "creator", "venue")
        page = next(filter(None, (getattr(saved, name, None) for name in names)), None)
    url = page.get_absolute_url() if page else ""
    kind = saved._meta.model_name
    if kind == "communitypost":
        return "reply" if saved.parent_id else "post", saved.pk, url
    if kind in CONTENT_TYPES:
        return CONTENT_TYPES[kind], saved.pk, url
    if kind == "userprofile":
        return "user", saved.user_id, ""
    about = page or saved
    return CONTENT_TYPES.get(about._meta.model_name, "profile"), about.pk, url


def ask_for_review(content_type, content_id, url, words, text):
    """Add what somebody wrote to the admins' list of reports."""
    words = ", ".join(sorted(words))
    report_to_admins(
        content_type, content_id, url, reason=f"[WORD FILTER] {words}\n\n{text[:1000]}",
        message=f"It was posted with words on your list: {words}" + (f"\n\nSee it: {site_url(url)}" if url else ""),
    )


def report_to_admins(content_type, content_id, url, reason, message):
    """A report made by the site itself, with an email unless there have been many."""
    from .models import Report

    report = Report.objects.create(
        content_type=content_type, content_id=str(content_id), content_url=url[:500], reason=reason,
    )
    # The list has them all. A flood shouldn't fill the admins' inboxes.
    if not too_many_attempts("word-filter-email", "admins", EMAILS_PER_HOUR, 3600):
        report_url = site_url(reverse("admin:core_report_change", args=[report.pk]))
        transaction.on_commit(partial(
            mail_site_admins,
            f"Please check a {report.get_content_type_display().lower()}",
            f"{message}\n\nRead or close the report: {report_url}",
        ))


def review_after_saving(instance, **kwargs):
    """Called when anything is saved. BlockedWordsMixin leaves the note."""
    found = instance.__dict__.pop("_words_to_review", None)
    if found:
        ask_for_review(*_describe(instance), *found)
