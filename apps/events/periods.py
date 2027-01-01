"""The days an event list can be limited to, such as this weekend."""

from datetime import datetime, time, timedelta

from django.db.models import Q
from django.utils import timezone

PERIODS = {"today": "Today", "weekend": "This weekend", "week": "Next 7 days"}


def _bounds(period, now):
    """The first moment of the period, and the first one after it, in local time."""
    today = timezone.localtime(now).date()

    def at(day, hour=0):
        return timezone.make_aware(datetime.combine(day, time(hour)))

    if period == "today":
        return at(today), at(today + timedelta(days=1))
    if period == "weekend":  # from Friday at 5 PM until the end of Sunday
        friday = today + timedelta(days=4 - today.weekday())
        return at(friday, 17), at(friday + timedelta(days=3))
    return at(today), at(today + timedelta(days=7))


def happening_in(period, now=None):
    """A filter for events on during the period, including any that began earlier. Use with not_over()."""
    first, after = _bounds(period, now or timezone.now())
    return Q(start_datetime__lt=after) & (Q(start_datetime__gte=first) | Q(end_datetime__gt=first))
