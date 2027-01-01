"""
Keep an account and everything in it, because the law or the police require it.

A hold suspends the account, so its owner can't change or delete anything, and
stops the clean-up in prune_old_data. The database refuses to delete an account
that is on hold. See "Illegal Content and Police Requests" in DEPLOYMENT.md.
"""

import hashlib
from urllib.parse import unquote, urlsplit

from django.conf import settings
from django.core.files.storage import default_storage, storages
from django.db import transaction
from django.utils import timezone

from .mail import mail_site_admins
from .models import LegalHold, ModerationEvent
from .suspension import set_suspended


# On local disk, private storage is part of MEDIA_ROOT, and this is the only
# folder there that nginx refuses. Evidence anywhere else would be public.
PRIVATE_FOLDER = "commerce/downloads/"


def is_on_hold(user):
    return LegalHold.objects.filter(user=user).exists()


@transaction.atomic
def place_hold(hold, actor):
    """Save a new LegalHold and suspend the account it is for."""
    hold.placed_by = actor
    hold.save()
    set_suspended(hold.user.profile, True, actor)
    ModerationEvent.log(
        ModerationEvent.EventType.HOLD_PLACED, actor=actor,
        target=hold.user.get_username(), detail=hold.reason,
    )


@transaction.atomic
def release_hold(hold, actor):
    """The account stays suspended, until an admin lifts that too."""
    ModerationEvent.log(
        ModerationEvent.EventType.HOLD_RELEASED, actor=actor,
        target=hold.user.get_username(), detail=hold.reason,
    )
    hold.delete()


def remind_about_holds():
    """Called every day. Emails the admins once a week about holds to review."""
    today = timezone.localdate()
    due = [
        hold for hold in LegalHold.objects.filter(review_on__lte=today).select_related("user")
        if (today - hold.review_on).days % 7 == 0
    ]
    if due:
        names = "\n".join(f"- {hold.user.get_username()}, since {hold.created_at:%Y-%m-%d}" for hold in due)
        mail_site_admins(
            "Please review a legal hold",
            f"These accounts are due for review:\n\n{names}\n\n"
            "In Django admin, under Legal holds, release each one or choose a later date. "
            "If you aren't sure it can go, ask your lawyer first.",
        )


def _digest(storage, name):
    digest = hashlib.sha256()
    with storage.open(name) as file:
        for chunk in file.chunks():
            digest.update(chunk)
    return digest.hexdigest()


def file_name_from(address):
    """The stored name of an uploaded file, from its address or its name."""
    path = unquote(urlsplit(address).path)
    media = urlsplit(settings.MEDIA_URL).path
    if media != "/":
        path = path.removeprefix(media)
    return path.lstrip("/")


def secure_file(name):
    """
    Move a public upload to private storage, where it has no address. Returns
    its new name and its SHA-256. The original goes only once the copy matches.
    """
    private = storages["paid_files"]
    before = _digest(default_storage, name)
    with default_storage.open(name) as file:
        kept_as = private.save(f"{PRIVATE_FOLDER}legal-hold/{name}", file)
    if _digest(private, kept_as) != before:
        raise OSError("The copy doesn't match the original, which was left where it is.")
    default_storage.delete(name)
    ModerationEvent.log(
        ModerationEvent.EventType.FILE_SECURED, target=name,
        detail=f"Kept as {kept_as}\nSHA-256 {before}",
    )
    return kept_as, before
