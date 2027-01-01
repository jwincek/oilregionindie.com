"""
Content-creation throttles and dedup (issue #86).

Deliberately DB-query-based, not cache-based: every guarded action is
authenticated, so per-user counting over ``created_at`` is the meaningful
axis, and the database is shared across gunicorn workers where the default
LocMemCache is not. This keeps the feed defended against volume spam
without adding a dependency or a cache-consistency assumption.

The exception is too_many_attempts(), for actions with no row to count:
anonymous forms and calls to other services. Production shares its cache
through Redis; without Redis, each worker keeps its own count.
"""
import math
from datetime import timedelta

from django.core.cache import cache
from django.utils import timezone

# Accounts younger than this get the stricter limits — the burst-and-burn
# spam account never ages past it, while a genuine new member hits a cap
# they'd rarely reach in normal use.
NEW_ACCOUNT_AGE_HOURS = 24


def is_new_account(user):
    return user.date_joined >= timezone.now() - timedelta(hours=NEW_ACCOUNT_AGE_HOURS)


def effective_limit(user, normal, strict):
    """The stricter cap for brand-new accounts, the normal cap otherwise."""
    return strict if is_new_account(user) else normal


def too_many_recent(model, window, limit, **filters):
    """
    True if ``limit`` or more rows matching ``filters`` were created within
    ``window`` (a timedelta). The model must have a ``created_at`` field.
    """
    cutoff = timezone.now() - window
    return model.objects.filter(created_at__gte=cutoff, **filters).count() >= limit


def time_to_wait(model, window, limit, **filters):
    """
    How long until another row is allowed, such as "3 minutes", or "" if one is
    allowed now. Counts the same way as too_many_recent().
    """
    now = timezone.now()
    recent = list(
        model.objects.filter(created_at__gt=now - window, **filters)
        .order_by("-created_at").values_list("created_at", flat=True)[:limit]
    )
    if len(recent) < limit:
        return ""
    minutes = max(1, math.ceil((recent[-1] + window - now).total_seconds() / 60))
    return f"{minutes} minute{'' if minutes == 1 else 's'}"


def is_duplicate(model, window, **fields):
    """
    True if an identical recent row (same ``fields``, typically same author
    and body) already exists within ``window`` — blocks the repeated repost.
    """
    cutoff = timezone.now() - window
    return model.objects.filter(created_at__gte=cutoff, **fields).exists()


def notify_once(window=timedelta(days=30), **fields):
    """
    Create a notification unless the same one was sent recently. For things a
    person can undo and redo at will, such as following or liking.
    """
    from .models import Notification
    if not is_duplicate(Notification, window, **fields):
        Notification.objects.create(**fields)


def too_many_attempts(action, who, limit, seconds):
    """
    Count one attempt at ``action`` by ``who`` (a user's pk or an IP address).
    True once there have been more than ``limit`` within ``seconds``.
    """
    key = f"throttle:{action}:{who}"
    if cache.add(key, 1, seconds):
        return limit < 1
    try:
        return cache.incr(key) > limit
    except ValueError:  # expired between the two calls
        cache.set(key, 1, seconds)
        return limit < 1
