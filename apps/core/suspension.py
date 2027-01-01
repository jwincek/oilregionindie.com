"""
Suspending someone hides what they put on the site, and lifting the suspension
brings back what it hid.

Profiles are hidden here, through the registry in profile_types.py. Apps hide
anything else by connecting to suspension_changed, or by leaving out suspended
authors when they list content, as CommunityPost.visible() does.
"""

from django.db import transaction
from django.dispatch import Signal

from .models import LegalHold, ModerationEvent
from .profile_types import all_profile_types

# Sent with user and suspended (True or False).
suspension_changed = Signal()


@transaction.atomic
def set_suspended(user_profile, suspended, actor=None):
    """Suspend a user, or lift it. Returns False if there was nothing to do."""
    if user_profile.is_suspended == suspended:
        return False
    if not suspended and LegalHold.objects.filter(user=user_profile.user).exists():
        return False  # release the hold first
    user_profile.is_suspended = suspended
    user_profile.save(update_fields=["is_suspended", "updated_at"])

    for kind in all_profile_types():
        status = kind.model.PublishStatus
        # Only bring back what the suspension hid, not a profile that an admin
        # hid for another reason.
        before, after = (
            ({"publish_status": status.PUBLISHED}, status.SUPPRESSED) if suspended
            else ({"publish_status": status.SUPPRESSED, "hidden_by_suspension": True},
                  status.PUBLISHED)
        )
        owned = kind.model.objects.filter(user=user_profile.user)
        for profile in owned.filter(**before):
            profile.publish_status = after
            profile.hidden_by_suspension = suspended
            profile.save(update_fields=["publish_status", "hidden_by_suspension", "updated_at"])
        if not suspended:
            owned.filter(hidden_by_suspension=True).update(hidden_by_suspension=False)

    suspension_changed.send(
        sender=type(user_profile), user=user_profile.user, suspended=suspended)
    types = ModerationEvent.EventType
    ModerationEvent.log(
        types.ACCOUNT_SUSPENDED if suspended else types.ACCOUNT_RESTORED,
        actor=actor, target=user_profile.user.get_username(),
    )
    return True
