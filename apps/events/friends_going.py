"""Which of a member's friends are going to an event. Only friends who share their plans."""

from collections import defaultdict

from apps.core.friends import friends_sharing_plans

from .models import EventRSVP


def who_is_going(user, events):
    """{event pk: [UserProfile, ...]} for these events, in the order they answered."""
    found = defaultdict(list)
    if user.is_authenticated and events:
        answers = EventRSVP.objects.filter(
            event__in=events, status=EventRSVP.Status.GOING, user__in=friends_sharing_plans(user),
        ).select_related("user__profile").order_by("created_at")
        for answer in answers:
            found[answer.event_id].append(answer.user.profile)
    return found


def and_more(profiles):
    """Two names at most: "Ann is", "Ann and Bo are", "Ann and 3 more are"."""
    names = [profile.get_display_name() for profile in profiles]
    if len(names) == 1:
        return f"{names[0]} is"
    if len(names) == 2:
        return f"{names[0]} and {names[1]} are"
    return f"{names[0]} and {len(names) - 1} more are"
