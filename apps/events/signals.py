from django.dispatch import receiver

from apps.core.suspension import suspension_changed

from .models import Event


@receiver(suspension_changed)
def hide_or_restore_events(sender, user, suspended, **kwargs):
    """Take a suspended person's events off the site, and put them back after."""
    events = Event.objects.filter(created_by=user)
    if suspended:
        events.filter(is_published=True).update(is_published=False, hidden_by_suspension=True)
        events.filter(awaiting_review=True).update(awaiting_review=False)
    else:
        events.filter(hidden_by_suspension=True).update(is_published=True, hidden_by_suspension=False)
