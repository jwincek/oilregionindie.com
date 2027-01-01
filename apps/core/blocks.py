"""
User-to-user blocking (issue #89).

A block is one-sided intent with two-sided effect: if A blocks B, neither
can book, follow, endorse, or notify the other, add them to a lineup, or list
an event at their venue. This is the self-service safety primitive that doesn't depend on an admin being awake — enforced at the
booking, follow, and notification boundaries.
"""


from django.db.models import Exists, OuterRef


def blocked_pair(field_a, field_b):
    """
    A queryset condition: true for rows where either of the users in these two
    fields has blocked the other.
    """
    from apps.core.models import UserProfile

    def has_blocked(blocker, blocked):
        return Exists(UserProfile.objects.filter(
            user=OuterRef(blocker), blocked_users=OuterRef(blocked)))

    return has_blocked(field_a, field_b) | has_blocked(field_b, field_a)


def is_blocked_between(user_a, user_b):
    """True if either user has blocked the other."""
    from apps.core.models import UserProfile

    if not (user_a and user_b):
        return False
    if not getattr(user_a, "is_authenticated", False):
        return False
    if not getattr(user_b, "is_authenticated", False):
        return False
    if user_a.pk == user_b.pk:
        return False
    return (
        UserProfile.objects.filter(user=user_a, blocked_users=user_b).exists()
        or UserProfile.objects.filter(user=user_b, blocked_users=user_a).exists()
    )


def toggle_block(user, other):
    """Block or unblock someone; returns True if now blocked. Blocking also
    drops any follows and friendship between the two so the block takes hold."""
    from .friends import part
    from .models import ModerationEvent
    from .profile_types import all_profile_types

    blocked = user.profile.blocked_users
    types = ModerationEvent.EventType
    if blocked.filter(pk=other.pk).exists():
        blocked.remove(other)
        ModerationEvent.log(types.USER_UNBLOCKED, actor=user, target=other.get_username())
        return False
    blocked.add(other)
    for kind in all_profile_types():
        for follower, owner in ((user, other), (other, user)):
            follows = getattr(follower.profile, kind.follow_field)
            follows.remove(*kind.model.objects.filter(user=owner))
    part(user, other)
    ModerationEvent.log(types.USER_BLOCKED, actor=user, target=other.get_username())
    return True
