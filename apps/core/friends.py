"""
Friends: two members who both agreed. A friend can see the other's fan page and,
unless that's turned off, the events they're going to.

Nobody can search for members, some of whom are as young as 13. People find each
other through a private link, or a fan page its owner chose to show.
"""

from django.contrib.auth import get_user_model
from django.db import transaction
from django.db.models import Q
from django.urls import reverse
from django.utils import timezone
from django.utils.crypto import get_random_string

from .blocks import is_blocked_between
from .models import Friendship, Notification, UserProfile
from .throttle import effective_limit, notify_once, too_many_attempts


def _between(a, b):
    return Friendship.objects.filter(Q(from_user=a, to_user=b) | Q(from_user=b, to_user=a))


def friends_of(user):
    """Everyone who is friends with this user, apart from suspended accounts."""
    agreed = Friendship.objects.filter(accepted_at__isnull=False)
    return get_user_model().objects.filter(
        Q(pk__in=agreed.filter(from_user=user).values("to_user"))
        | Q(pk__in=agreed.filter(to_user=user).values("from_user")),
        is_active=True, profile__is_suspended=False,
    ).select_related("profile").order_by("pk")


def friends_sharing_plans(user):
    return friends_of(user).filter(profile__shares_plans=True)


def are_friends(a, b):
    return _between(a, b).filter(accepted_at__isnull=False).exists()


def requests_to(user):
    """People waiting for this user's answer."""
    return Friendship.objects.filter(
        to_user=user, accepted_at=None, declined_at=None,
        from_user__is_active=True, from_user__profile__is_suspended=False,
    ).select_related("from_user__profile")


def requests_from(user):
    """Everyone this user is waiting for. A declined request still looks open."""
    return Friendship.objects.filter(
        from_user=user, accepted_at=None, taken_back=False).select_related("to_user__profile")


def reachable(profile, viewer):
    """True if these two may have anything to do with each other."""
    return (
        profile.user.is_active and not profile.is_suspended
        and not is_blocked_between(viewer, profile.user)
    )


def can_see_page(viewer, profile):
    """
    A fan page is for its owner, their friends, and members if it's turned on.
    Admins can open one that was reported, but don't see its events.
    """
    if viewer == profile.user or viewer.has_perm("core.change_userprofile"):
        return True
    return reachable(profile, viewer) and (profile.has_fan_page or are_friends(viewer, profile.user))


def friend_code(profile):
    """The secret part of a member's friend link, made the first time it's needed."""
    if not profile.friend_code:
        new_friend_code(profile)
    return profile.friend_code


def new_friend_code(profile):
    """Make a new link. The old one stops working."""
    profile.friend_code = get_random_string(22)
    # update(), because this isn't a change worth a history row
    UserProfile.objects.filter(pk=profile.pk).update(friend_code=profile.friend_code)


@transaction.atomic
def ask(sender, other):
    """
    Ask to be friends, or accept if the other person already asked. The caller
    checks that the sender may see the other. Returns a message for the sender.
    """
    name = other.profile.get_display_name()
    if sender == other:
        return "That's your own link. Send it to a friend."
    if are_friends(sender, other):
        return f"You and {name} are already friends."
    if _between(other, sender).filter(from_user=other, taken_back=False).exists():
        accept(sender, other)
        return f"You and {name} are now friends."
    if too_many_attempts("friend-request", sender.pk, effective_limit(sender, 20, 10), 86400):
        return "You've asked a lot of people today. Please try again tomorrow."
    request, new = Friendship.objects.get_or_create(from_user=sender, to_user=other)
    if request.taken_back:
        request.taken_back = False
        request.save(update_fields=["taken_back"])
    if new:
        notify_once(
            recipient=other, actor=sender, notification_type=Notification.NotificationType.FRIEND,
            message=f"{sender.profile.get_display_name()} asked to be friends",
            url=reverse("friends"),
        )
    return f"We asked {name}. You'll be friends if they accept."


def accept(user, other):
    """Accept the other's request. Returns False if there isn't one."""
    changed = Friendship.objects.filter(from_user=other, to_user=user, accepted_at=None).update(
        accepted_at=timezone.now(), declined_at=None)
    if changed:
        Friendship.objects.filter(from_user=user, to_user=other).delete()
        notify_once(
            recipient=other, actor=user, notification_type=Notification.NotificationType.FRIEND,
            message=f"{user.profile.get_display_name()} is now your friend",
            url=reverse("member_page", args=[user.profile.pk]),
        )
    return bool(changed)


def decline(user, other):
    Friendship.objects.filter(from_user=other, to_user=user, accepted_at=None).update(declined_at=timezone.now())


def remove(user, other):
    """Stop being friends, or take back a request."""
    _between(user, other).filter(accepted_at__isnull=False).delete()
    Friendship.objects.filter(from_user=user, to_user=other, declined_at=None).delete()
    Friendship.objects.filter(from_user=user, to_user=other).update(taken_back=True)


def part(a, b):
    """Forget everything between two people, because one blocked the other."""
    _between(a, b).delete()
