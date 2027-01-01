"""
Emails and in-app notifications about profile review and feedback.
"""

import logging

from django.conf import settings
from django.urls import reverse

from .mail import admin_emails, mail_site_admins, send_site_mail
from .models import Notification
from .names import pages_named
from .site_url import site_url

logger = logging.getLogger(__name__)


def profile_type_of(profile):
    """Return "creator" or "venue" without importing either app."""
    return profile._meta.model_name.removesuffix("profile")


def notify_admin_profile_submitted(profile):
    """
    Send an email to site admins when a profile is submitted for review.
    Works for both CreatorProfile and VenueProfile.
    """
    profile_type = profile_type_of(profile).title()
    name = str(profile)
    same = "\n".join(
        f"- {profile_type_of(page).title()}, {page.get_publish_status_display().lower()}: {site_url(page.get_absolute_url())}"
        for page in pages_named(name, ("published", "pending")) if page != profile
    )
    warning = f"Another page has this name. Check that this isn't a copy:\n{same}\n\n" if same else ""

    admin_path = reverse(
        f"admin:{profile._meta.app_label}_{profile._meta.model_name}_change",
        args=[profile.pk],
    )
    subject = f"New {profile_type} profile submitted: {name}"
    message = (
        f"A new {profile_type.lower()} profile has been submitted for review.\n\n"
        f"Name: {name}\n"
        f"Slug: {profile.slug}\n"
        f"Submitted by: {profile.user.email if profile.user else '(unclaimed profile)'}\n\n"
        f"{warning}"
        f"Review it in the Django admin:\n"
        f"  {site_url(admin_path)}"
    )

    send_site_mail(subject, message, admin_emails() or [settings.DEFAULT_FROM_EMAIL])


def notify_profile_approved(profile):
    """
    Notify a creator or venue owner that their profile has been approved.
    Sends both an in-app notification and an email.
    """
    profile_type = profile_type_of(profile)
    name = str(profile)
    url = profile.get_absolute_url()

    # Unclaimed (admin-seeded) profiles have no owner to notify.
    if profile.user is None:
        return

    # In-app notification
    Notification.objects.create(
        recipient=profile.user,
        notification_type=Notification.NotificationType.PROFILE_APPROVED,
        message=f"Your {profile_type} profile \"{name}\" has been approved and is now live!",
        url=url,
    )

    # Email notification
    send_site_mail(
        subject=f"Your {profile_type} profile is live!",
        message=(
            f"Great news — your {profile_type} profile \"{name}\" has been approved "
            f"and is now visible in the directory.\n\n"
            f"View your profile: {site_url(url)}\n\n"
            f"You can continue editing your profile, adding media, setting availability, "
            f"and managing social links at any time.\n\n"
            f"Welcome to the community!\n"
            f"{settings.WAGTAIL_SITE_NAME}"
        ),
        to=[profile.user.email],
    )


def notify_page_handed_over(page):
    """Tell a manager that they now own a page, because its owner left."""
    name, url = str(page), page.get_absolute_url()
    message = f"You now own \"{name}\". Its owner deleted their account and chose you to take it over."
    Notification.objects.create(
        recipient=page.user,
        notification_type=Notification.NotificationType.PROFILE_APPROVED,
        message=message, url=url,
    )
    send_site_mail(
        subject=f"You now own {name}",
        message=(
            f"{message}\n\nThe page: {site_url(url)}\n\n"
            f"Please check its contact details and links, because some may belong to the old owner. "
            f"If it sells things, connect your own payment account before selling again.\n\n"
            f"If you don't want to own it, reply to this email or contact us."
        ),
        to=[page.user.email],
        signed=True,
    )


def notify_profile_returned(profile):
    """Tell an owner that their waiting profile is a draft again."""
    if profile.user is None:
        return
    name, url = str(profile), profile.get_absolute_url()
    message = (
        f"\"{name}\" wasn't approved yet, so it is a draft again. "
        "You can change it and submit it again."
    )
    Notification.objects.create(
        recipient=profile.user,
        notification_type=Notification.NotificationType.PROFILE_APPROVED,
        message=message, url=url,
    )
    send_site_mail(
        subject="Your profile needs changes",
        message=(
            f"{message}\n\nYour profile: {site_url(url)}\n\n"
            f"Contact us if you have questions."
        ),
        to=[profile.user.email],
        signed=True,
    )


def notify_profile_claimed(profile):
    """Tell someone that the profile they claimed is now theirs."""
    name, url = str(profile), profile.get_absolute_url()
    Notification.objects.create(
        recipient=profile.user,
        notification_type=Notification.NotificationType.PROFILE_APPROVED,
        message=f"\"{name}\" is now connected to your account.",
        url=url,
    )
    send_site_mail(
        subject=f"{name} is now yours",
        message=(
            f"We've connected \"{name}\" to your account, so you can edit it and "
            f"answer booking requests.\n\n"
            f"Your profile: {site_url(url)}"
        ),
        to=[profile.user.email],
        signed=True,
    )


def notify_admin_feedback(feedback):
    """Email the admins a new piece of feedback, with links to act on it."""
    tags = ", ".join(tag.name for tag in feedback.tags.all())
    details = [
        ("From", feedback.contact or "anonymous"),
        ("Tags", tags),
        ("Page", site_url(feedback.page_url) if feedback.page_url else ""),
        ("Browser", feedback.browser),
        ("Window", feedback.window_size),
        ("Version", feedback.version),
    ]
    admin_path = reverse("admin:core_feedback_change", args=[feedback.pk])
    mail_site_admins(
        subject=f"Feedback: {feedback.get_kind_display()}",
        message=(
            f"{feedback.body}\n\n"
            + "".join(f"{label}: {value}\n" for label, value in details if value)
            + f"\nSort or answer it:\n  {site_url(admin_path)}"
        ),
    )


def notify_admin_takedown(report, urgent):
    """
    Email the admins a request to remove something. What it says can be very
    personal, so the email only links to it.
    """
    emails = admin_emails()
    if not emails:
        logger.error("A removal request is waiting, but DJANGO_ADMINS is empty.")
        return

    admin_path = reverse("admin:core_report_change", args=[report.pk])
    deadline = (
        "It is about an intimate image. The law gives you 48 hours from now to remove it, "
        "and any identical copies you know of.\n\n" if urgent else "")
    try:
        send_site_mail(
            subject="URGENT: remove within 48 hours" if urgent else "Removal request",
            message=(
                f"Someone asked for something to be removed.\n\n{deadline}"
                f"Read the request:\n  {site_url(admin_path)}"
            ),
            to=emails,
            fail_silently=False,
        )
    except OSError:  # includes every SMTP error
        logger.exception("Couldn't email the admins about a removal request.")


def notify_admin_profile_changed(change):
    """Email the admins that an approved profile's name, images, or links changed."""
    name = " ".join(str(change.profile).split())
    mail_site_admins(
        subject=f"Approved profile changed: {name}",
        message=(
            f"{change.details}\n\n"
            f"Changed by: {change.changed_by.email}\n"
            f"See the profile: {site_url(change.profile.get_absolute_url())}\n"
            f"Mark it as checked: {site_url(reverse('admin:core_profilechange_change', args=[change.pk]))}\n\n"
            f"Until you do, more changes to this profile are added there, with at most one email a day.\n"
            f"Turn these alerts off: "
            f"{site_url(reverse('wagtailsettings:edit', args=['core', 'moderationsettings']))}"
        ),
    )


def notify_manager_invited(invitation, user):
    """
    Invite somebody to help manage a page. ``user`` is their account, if they
    have one. The email may reach a stranger, so the only text in it that a
    member wrote is the page's name.
    """
    name = str(invitation.page)
    url = reverse("manager_invitation", args=[invitation.pk])
    if user:
        Notification.objects.create(
            recipient=user, actor=invitation.invited_by,
            notification_type=Notification.NotificationType.PROFILE_APPROVED,
            message=f"You're invited to help manage \"{name}\".", url=url,
        )
    send_site_mail(
        subject=f"Would you help manage {name}?",
        message=(
            f"The owner of \"{name}\" on {settings.WAGTAIL_SITE_NAME} has invited you to help manage its page. "
            f"You could edit the page and answer its booking requests.\n\n"
            f"See the page and accept or decline: {site_url(url)}\n\n"
            f"You need an account that uses this email address. You can create one from that link.\n\n"
            f"The invitation lasts {invitation.LIFETIME_DAYS} days. If you weren't expecting it, "
            f"you can ignore this email and nothing will happen."
        ),
        to=[invitation.email],
        signed=True,
    )


def notify_page_deleted(name, managers):
    """Tell the people who helped run a page that its owner deleted it."""
    Notification.objects.bulk_create(
        Notification(
            recipient=manager,
            notification_type=Notification.NotificationType.PROFILE_APPROVED,
            message=f"{name}, a page you helped manage, was deleted by its owner.",
        ) for manager in managers
    )


def notify_manager_change(page, recipient, actor, message):
    """An in-app note that somebody joined, left, or was removed from a page."""
    Notification.objects.create(
        recipient=recipient, actor=actor,
        notification_type=Notification.NotificationType.PROFILE_APPROVED,
        message=message, url=page.get_absolute_url() if page.is_published else "",
    )
