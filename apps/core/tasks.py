"""
Django Q async tasks for the core app.
"""


def send_weekly_digests():
    """
    Old path of apps.hub.tasks.send_weekly_digests. Django Q stores a job's
    path in the database, so schedules created before the move still call this
    one. Rerunning setup_schedules updates them.
    """
    from apps.hub.tasks import send_weekly_digests as moved_task
    return moved_task()


def remind_unverified_users():
    """
    Task for Django Q scheduler — reminds users who haven't verified
    their email after 24 hours (up to 7 days old).
    """
    from datetime import timedelta

    from django.conf import settings
    from django.core.mail import send_mail
    from django.utils import timezone

    from allauth.account.models import EmailAddress

    cutoff = timezone.now() - timedelta(hours=24)
    max_age = timezone.now() - timedelta(days=7)

    unverified = EmailAddress.objects.filter(
        verified=False,
        user__date_joined__lt=cutoff,
        user__date_joined__gt=max_age,
    ).select_related("user")

    verified_user_ids = EmailAddress.objects.filter(
        verified=True,
    ).values_list("user_id", flat=True)
    unverified = unverified.exclude(user_id__in=verified_user_ids)

    site_name = getattr(settings, "WAGTAIL_SITE_NAME", "Oil Region Creative Hub")
    sent = 0
    for email_obj in unverified:
        send_mail(
            subject=f"[{site_name}] Don't forget to verify your email",
            message=(
                f"Hi!\n\n"
                f"You signed up for {site_name} but haven't verified your email address yet. "
                f"Without verification, you won't be able to create a profile or interact with the community.\n\n"
                f"Check your inbox for the original verification email, or sign in to request a new one.\n\n"
                f"If you didn't sign up, you can ignore this message.\n\n"
                f"{site_name}"
            ),
            from_email=None,
            recipient_list=[email_obj.email],
            fail_silently=True,
        )
        sent += 1

    return f"Sent {sent} verification reminder(s)"


def geocode_pending_addresses():
    """
    Task for Django Q scheduler — daily sweep so newly registered
    addresses get coordinates (for the map and distances) without an operator
    running geocode_addresses by hand.
    """
    from apps.core.geocoding import geocode_all_pending

    success, total = geocode_all_pending()
    return f"Geocoded {success} of {total} pending address(es)"


def prune_old_data():
    """
    Tiered-retention pruning (issue #93): age out routine change-history and
    stale notifications so we don't hoard data. Safety facts live durably in
    ModerationEvent, so this never touches the accountability record.

    Windows come from settings (HISTORY_RETENTION_DAYS / *_RETENTION_DAYS).
    """
    from datetime import timedelta

    from django.conf import settings
    from django.core.management import call_command
    from django.utils import timezone

    from apps.core.models import (
        Feedback, ManagerInvitation, Notification, ProfileChange, Report,
    )

    history_days = getattr(settings, "HISTORY_RETENTION_DAYS", 180)
    notif_days = getattr(settings, "NOTIFICATION_RETENTION_DAYS", 90)
    report_days = getattr(settings, "RESOLVED_REPORT_RETENTION_DAYS", 365)
    now = timezone.now()

    # Routine field-level change-history (simple_history) across all models.
    call_command("clean_old_history", auto=True, days=history_days, verbosity=0)

    # These hold old names and links, so they go when the history does.
    ProfileChange.objects.filter(
        updated_at__lt=now - timedelta(days=history_days),
    ).delete()

    notif_deleted, _ = Notification.objects.filter(
        is_read=True, created_at__lt=now - timedelta(days=notif_days),
    ).delete()

    # Resolved reports: the report_filed fact + snapshot are preserved in
    # ModerationEvent, so the report row itself can age out once closed.
    report_deleted, _ = Report.objects.filter(
        status__in=["reviewed", "dismissed", "action_taken"],
        resolved_at__lt=now - timedelta(days=report_days),
    ).delete()

    # Failed sign-ins hold an address. axes clears old ones only when someone
    # else signs in or fails to. It needs them for AXES_COOLOFF_TIME at most.
    from axes.models import AccessAttempt
    AccessAttempt.objects.filter(attempt_time__lt=now - timedelta(days=1)).delete()

    # An invitation holds somebody's email address, and no longer works.
    ManagerInvitation.objects.filter(
        created_at__lt=now - timedelta(days=ManagerInvitation.LIFETIME_DAYS),
    ).delete()

    # Closed feedback can hold an email address, so it goes on the same terms.
    feedback_deleted, _ = Feedback.objects.filter(
        closed_at__lt=now - timedelta(days=report_days),
    ).delete()

    return (f"history pruned (>{history_days}d); "
            f"notifications -{notif_deleted}; resolved reports -{report_deleted}; "
            f"closed feedback -{feedback_deleted}")


def _deleted_profiles(user_pk):
    """
    The user's profiles that no longer exist, by model. Records about them,
    such as a booking someone else sent, went too, so their history must go.
    A profile that was handed to somebody else still exists and is left out.
    """
    from django.apps import apps

    gone = {}
    for model in apps.get_models():
        manager = getattr(model, "history", None)
        if manager is None or "user" not in {f.name for f in model._meta.fields}:
            continue
        ids = set(manager.model.objects.filter(user_id=user_pk).values_list(model._meta.pk.attname, flat=True))
        ids -= set(model.objects.filter(pk__in=ids).values_list("pk", flat=True))
        if ids:
            gone[model] = ids
    return gone


def purge_user_history(user_pk):
    """
    Delete the change-history tied to a specific user so account deletion is
    real erasure, not a soft hide (issue #93). Call *after* user.delete() —
    simple_history copies the original FKs without DB constraints, so the
    user_id/reporter_id/initiated_by_id values survive the delete and still
    identify the rows (including the deletion-marker rows the cascade made).

    ModerationEvent is intentionally NOT touched: the safety record persists.
    """
    return _purge_history(
        _deleted_profiles(user_pk), user_pk, ("user", "reporter", "initiated_by", "history_user"))


def purge_page_history(model, page_pk):
    """The same for one deleted page. Call it after page.delete()."""
    return _purge_history({model: {page_pk}})


def _purge_history(gone, user_pk=None, user_fields=()):
    """Delete history about the deleted profiles in `gone`, and about the user."""
    from django.apps import apps
    from django.db.models import Q

    total = 0
    for model in apps.get_models():
        manager = getattr(model, "history", None)
        if manager is None:
            continue
        hist_model = manager.model
        names = {f.name for f in hist_model._meta.fields}
        q = Q()
        matched = False
        if gone.get(model):
            q |= Q(**{f"{model._meta.pk.attname}__in": gone[model]})
            matched = True
        for fname in user_fields:
            if fname in names:
                q |= Q(**{f"{fname}_id": user_pk})
                matched = True
        for field in hist_model._meta.fields:
            if field.is_relation and gone.get(field.related_model):
                q |= Q(**{f"{field.attname}__in": gone[field.related_model]})
                matched = True
        if matched:
            deleted, _ = hist_model.objects.filter(q).delete()
            total += deleted
    return total
