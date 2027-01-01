"""
What has to be settled before an account or a single page is deleted: reasons
it can't be deleted yet, and who takes over the pages that other people help run.

Apps register checks in AppConfig.ready(), so core can ask without importing
them. A check takes the user, or the page, and returns a sentence to show the
owner, or None.
"""

from dataclasses import dataclass

from django.dispatch import Signal

from .profile_types import all_profile_types

_checks = []
_page_checks = []


def register_deletion_check(check):
    _checks.append(check)


def register_page_deletion_check(check):
    _page_checks.append(check)


def page_deletion_problem(page):
    """The first reason not to delete this page now, or None."""
    return next(filter(None, (check(page) for check in _page_checks)), None)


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

# Sent with user just before an account goes, once shared pages have changed
# hands: the last chance to tell people about what goes with it. Notices must
# not name the user as their actor, or they go too.
account_closing = Signal()

DELETE_PAGE = "delete"


@dataclass(frozen=True)
class SharedPage:
    """A page this user owns and other people manage."""

    key: str
    page: object
    # Managers who can become its owner, and those who can't because of a
    # profile they already have: see profile_in_the_way().
    able: list
    unable: list

    @property
    def field_name(self):
        return f"page-{self.key}-{self.page.pk}"


def owned_pages(user):
    """The user's pages: a list of SharedPage, and the ones nobody else manages."""
    shared, alone = [], []
    for kind in all_profile_types():
        for page in kind.model.objects.filter(user=user):
            managers = list(
                page.managers.filter(is_active=True, profile__is_suspended=False)
                .exclude(pk=user.pk).select_related("profile").order_by("username")
            )
            if not managers:
                alone.append(page)
                continue
            able, unable = [], []
            for manager in managers:
                (unable if page.profile_in_the_way(manager) else able).append(manager)
            shared.append(SharedPage(kind.key, page, able=able, unable=unable))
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
