"""
Inviting people to help manage a page.

Only the owner invites, and nobody becomes a manager without agreeing. The
invitation goes to an email address, and only an account that has confirmed
that address can answer it. The owner sees the same thing whether or not the
address has an account, or its owner has blocked them.
"""

from datetime import timedelta

from allauth.account.models import EmailAddress
from django.db import transaction
from django.utils import timezone

from .blocks import is_blocked_between
from .models import ManagerInvitation
from .notifications import notify_manager_change, notify_manager_invited


def _current(rows=None):
    """Invitations that haven't expired, answered or not."""
    rows = ManagerInvitation.objects if rows is None else rows
    cutoff = timezone.now() - timedelta(days=ManagerInvitation.LIFETIME_DAYS)
    return rows.filter(created_at__gte=cutoff)


def _account_for(email):
    address = EmailAddress.objects.filter(
        email__iexact=email, verified=True).select_related("user__profile").first()
    return address.user if address else None


def _confirmed_emails(user):
    return [
        email.lower() for email in
        EmailAddress.objects.filter(user=user, verified=True).values_list("email", flat=True)
    ]


def sent_for(page):
    """The page's invitations, for its owner to see."""
    return _current(page.manager_invitations)


def problem_with(page, email):
    """Why the owner can't invite this address, or None."""
    if email == page.user.email.lower() or email in _confirmed_emails(page.user):
        return "That's your own address."
    sent = sent_for(page).filter(email=email).first()
    if sent and sent.status == ManagerInvitation.Status.DECLINED:
        return "They declined an invitation recently, so you can't ask again yet."
    if sent:
        return "You've already invited this address."
    account = _account_for(email)
    if account and page.managers.filter(pk=account.pk).exists():
        return "They already help manage this page."
    return None


def invite(page, email):
    """Send an invitation from the page's owner. Check problem_with() first."""
    page.manager_invitations.filter(email=email).delete()  # an expired one
    invitation = page.manager_invitations.create(email=email, invited_by=page.user)
    account = _account_for(email)
    if account is None:
        notify_manager_invited(invitation, None)
    elif (
        account.is_active and not account.profile.is_suspended
        and not is_blocked_between(page.user, account)
    ):
        notify_manager_invited(invitation, account)
    return invitation


def is_open(invitation):
    """
    True if it can still be answered: the page is public and still belongs to
    the person who sent it.
    """
    return (
        invitation.status == ManagerInvitation.Status.PENDING
        and invitation.page.is_published
        and invitation.page.user_id == invitation.invited_by_id
    )


def find_open(pk):
    """The invitation with this id if it can still be answered, or None."""
    invitation = _current().select_related("creator", "venue", "invited_by").filter(pk=pk).first()
    return invitation if invitation and is_open(invitation) else None


def is_for(invitation, user):
    return (
        invitation.email in _confirmed_emails(user)
        and not is_blocked_between(invitation.invited_by, user)
    )


def invitations_for(user):
    """Invitations waiting for this user's answer."""
    waiting = _current().filter(
        email__in=_confirmed_emails(user), status=ManagerInvitation.Status.PENDING,
    ).select_related("creator", "venue", "invited_by")
    return [i for i in waiting if is_open(i) and not is_blocked_between(i.invited_by, user)]


@transaction.atomic
def accept(invitation, user):
    page = invitation.page
    page.managers.add(user)
    invitation.delete()
    notify_manager_change(
        page, page.user, user,
        f"{user.profile.get_display_name()} accepted your invitation and now helps manage \"{page}\".",
    )


def decline(invitation):
    invitation.status = ManagerInvitation.Status.DECLINED
    invitation.save(update_fields=["status"])


def forget_invitations_to(user):
    """Erase the address of someone who is deleting their account."""
    emails = {*_confirmed_emails(user), user.email.lower()} - {""}
    ManagerInvitation.objects.filter(email__in=emails).delete()
