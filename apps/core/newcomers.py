"""Who counts as a new account nobody has vouched for."""

from datetime import timedelta

from django.db.models import Q
from django.utils import timezone

from .profile_types import all_profile_types

# After this long, what an account publishes no longer waits for an admin.
NEW_ACCOUNT_DAYS = 7


def is_unvouched(user):
    """True for a new account, unless an admin has approved a profile the user runs."""
    if user.is_staff or user.date_joined < timezone.now() - timedelta(days=NEW_ACCOUNT_DAYS):
        return False
    return not any(
        kind.model.objects.filter(
            Q(user=user) | Q(managers=user), publish_status="published",
        ).exists()
        for kind in all_profile_types()
    )
