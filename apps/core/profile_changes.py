"""
Tell the admins when an approved profile changes its name, images, or links.

Approval covers what the profile looked like on the day, so this is how a
profile that turns into something else gets noticed. Admins can switch it off
under Settings > Moderation in the CMS.

Wrap every save that a member can make to those fields:

    with watch_profile(venue, request.user):
        form.save()
"""

from contextlib import contextmanager
from datetime import timedelta

from django.utils import timezone

from .models import ModerationSettings, ProfileChange
from .names import pages_named
from .notifications import notify_admin_profile_changed

# While a change is unchecked, later ones are added to it. This is how often
# they may send another email.
EMAIL_INTERVAL = timedelta(days=1)


@contextmanager
def watch_profile(profile, user):
    # Read from the database: a validated form has already changed `profile`.
    before = _snapshot(profile)
    yield
    if before["published"] and not user.is_staff:
        lines = _differences(before, _snapshot(profile))
        if lines and ModerationSettings.load().alert_on_profile_changes:
            _record(profile, user, lines)


def _snapshot(profile):
    saved = type(profile).objects.get(pk=profile.pk)
    return {
        "published": saved.is_published,
        "name": str(saved),
        "profile_image": saved.profile_image.name,
        "header_image": saved.header_image.name,
        "links": saved.public_links(),
    }


def _differences(before, after):
    lines = []
    if before["name"] != after["name"]:
        lines.append(f'Name: "{before["name"]}" is now "{after["name"]}"')
        if len(pages_named(after["name"])) > 1:
            lines.append("Another page already has this name")
    for field, label in (("profile_image", "Profile image"), ("header_image", "Header image")):
        old, new = before[field], after[field]
        if old != new:
            lines.append(f"{label} {'changed' if old and new else 'added' if new else 'removed'}")
    lines += [f"Link removed: {link}" for link in before["links"] if link not in after["links"]]
    lines += [f"Link added: {link}" for link in after["links"] if link not in before["links"]]
    return lines


def _record(profile, user, lines):
    # The foreign key is named after the profile type: creator or venue.
    owner = {profile._meta.model_name.removesuffix("profile"): profile}
    change = ProfileChange.objects.filter(is_checked=False, **owner).first()
    if change is None:
        change = ProfileChange(**owner)
    change.add(lines, user)
    now = timezone.now()
    send = change.emailed_at is None or change.emailed_at < now - EMAIL_INTERVAL
    if send:
        change.emailed_at = now
    change.save()
    if send:
        notify_admin_profile_changed(change)
