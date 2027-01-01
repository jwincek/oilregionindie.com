"""
Email digest compilation — gathers recent activity for a user's followed
creators and venues, and sends a summary email.
"""

from datetime import timedelta

from django.conf import settings
from django.core.mail import send_mail
from django.db.models import Q
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils import timezone

from apps.community.models import CommunityPost, Opportunity
from apps.core.models import UserProfile
from apps.core.site_url import site_url
from apps.events.models import Event


def compile_digest(user_profile, since):
    """
    Gather recent activity for a user's followed creators and venues.
    Returns a dict of activity sections, or None if there's nothing to report.
    """
    followed_creators = user_profile.followed_creators.all()
    followed_venues = user_profile.followed_venues.all()

    if not followed_creators.exists() and not followed_venues.exists():
        return None

    # New events from followed venues or featuring followed creators
    now = timezone.now()
    coming = Event.objects.filter(
        Event.not_over(now), is_published=True,
    ).exclude(status=Event.Status.CANCELLED)
    new_events = coming.filter(
        created_at__gte=since,
    ).filter(
        Q(venue__in=followed_venues) | Q(creators__in=followed_creators)
    ).select_related("venue").order_by("start_datetime").distinct()[:10]

    # Community posts from followed creators' users
    followed_user_ids = list(followed_creators.values_list("user_id", flat=True))
    posts = CommunityPost.visible() if settings.FEATURE_COMMUNITY else CommunityPost.objects.none()
    new_posts = posts.filter(
        author_id__in=followed_user_ids,
        parent__isnull=True,
        created_at__gte=since,
    ).select_related("author__profile")[:10]

    # Events starting at followed venues in the next 14 days. Not those already
    # under way, or a long exhibit would be in every digest until it ends.
    upcoming_events = coming.filter(
        venue__in=followed_venues,
        start_datetime__range=(now, now + timedelta(days=14)),
    ).exclude(pk__in=[event.pk for event in new_events]).select_related("venue").order_by("start_datetime")[:5]

    # New opportunities, whoever posted them: they're few, and they expire.
    opportunities = Opportunity.open() if settings.FEATURE_COMMUNITY else Opportunity.objects.none()
    new_opportunities = opportunities.filter(created_at__gte=since)[:5]

    if not any(found.exists() for found in (new_events, new_posts, upcoming_events, new_opportunities)):
        return None

    return {
        "new_events": new_events,
        "new_posts": new_posts,
        "upcoming_events": upcoming_events,
        "new_opportunities": new_opportunities,
        "followed_creators": followed_creators,
        "followed_venues": followed_venues,
    }


def send_digest(user_profile, since=None):
    """
    Compile and send a digest email to a single user.
    Returns True if sent, False if nothing to report.
    """
    if since is None:
        since = timezone.now() - timedelta(days=7)

    activity = compile_digest(user_profile, since)
    if not activity:
        return False

    site_name = getattr(settings, "WAGTAIL_SITE_NAME", "Oil Region Creative Hub")
    subject = f"[{site_name}] Your weekly digest"

    context = {
        "user_profile": user_profile,
        "site_name": site_name,
        "base_url": site_url(""),
        "preferences_url": site_url(reverse("preferences")),
        **activity,
    }
    text_body = render_to_string("hub/emails/digest.txt", context)

    send_mail(
        subject=subject,
        message=text_body,
        from_email=None,
        recipient_list=[user_profile.user.email],
        fail_silently=True,
    )
    return True


def send_all_digests(since=None):
    """
    Send digest emails to all users who have email_digest enabled
    and are following at least one creator or venue.
    Returns (sent_count, skipped_count).
    """
    if since is None:
        since = timezone.now() - timedelta(days=7)

    profiles = UserProfile.objects.filter(
        email_digest=True, is_suspended=False, user__is_active=True,
    ).select_related("user").prefetch_related(
        "followed_creators", "followed_venues"
    )

    sent = 0
    skipped = 0

    for profile in profiles:
        if send_digest(profile, since):
            sent += 1
        else:
            skipped += 1

    return sent, skipped
