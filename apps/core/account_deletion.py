"""
What has to be settled before an account is deleted: reasons it can't be
deleted yet, and who takes over the pages that other people help run.

Apps register a check in AppConfig.ready(), so core can ask without importing
them. A check takes the user and returns a sentence to show them, or None.
"""

from dataclasses import dataclass

from django.dispatch import Signal

from .profile_types import all_profile_types

_checks = []


def register_deletion_check(check):
    _checks.append(check)


def deletion_problem(user):
    """The first reason not to delete this account now, or None."""
    return next(filter(None, (check(user) for check in _checks)), None)


# ---------------------------------------------------------------------------
# Pages that other people help run
# ---------------------------------------------------------------------------

# Sent with page, old_owner, and new_owner after a page changes hands. The old
# owner's account is about to be deleted, and everything it owns goes with it,
# so an app that wants its records to stay with the page moves them here.
page_handed_over = Signal()

DELETE_PAGE = "delete"


@dataclass(frozen=True)
class SharedPage:
    """A page this user owns and other people manage."""

    key: str
    page: object
    # Managers who can become its owner, and those who can't because their
    # account already has the one profile of this kind that it may hold.
    able: list
    unable: list

    @property
    def field_name(self):
        return f"page-{self.key}-{self.page.pk}"


def owned_pages(user):
    """The user's pages: a list of SharedPage, and the ones nobody else manages."""
    shared, alone = [], []
    for kind in all_profile_types():
        one_each = kind.model._meta.get_field("user").one_to_one
        for page in kind.model.objects.filter(user=user):
            managers = list(
                page.managers.filter(is_active=True, profile__is_suspended=False)
                .exclude(pk=user.pk).select_related("profile").order_by("username")
            )
            if not managers:
                alone.append(page)
                continue
            taken = set()
            if one_each:
                taken = set(kind.model.objects.filter(user__in=managers).values_list("user_id", flat=True))
            shared.append(SharedPage(
                kind.key, page,
                able=[m for m in managers if m.pk not in taken],
                unable=[m for m in managers if m.pk in taken],
            ))
    return shared, alone


def read_choices(shared, data):
    """
    What the user chose for each shared page, as (page, new owner or None)
    pairs. Returns None if a page has no valid answer.
    """
    choices = []
    for item in shared:
        answer = data.get(item.field_name, "")
        new_owner = next((m for m in item.able if str(m.pk) == answer), None)
        if new_owner is None and answer != DELETE_PAGE:
            return None
        choices.append((item.page, new_owner))
    return choices


def hand_over(page, new_owner):
    """Make a manager the owner of a page whose owner is leaving."""
    old_owner = page.user
    page.user = new_owner
    # This is the old owner's bank connection. The new owner sets up their own.
    page.stripe_account_id = ""
    page.stripe_onboarded = False
    # An admin decides about a page that is hidden, not the new owner's record.
    page.hidden_by_suspension = False
    page.save()
    page.managers.remove(new_owner)
    page_handed_over.send(
        sender=type(page), page=page, old_owner=old_owner, new_owner=new_owner)
