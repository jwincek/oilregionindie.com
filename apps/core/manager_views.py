"""Who helps manage a page: the Managers tab, and answering an invitation."""

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from . import manager_invitations as invitations
from .forms import ManagerInviteForm
from .inline_forms import render_inline_form
from .models import ManagerInvitation
from .notifications import notify_manager_change
from .throttle import effective_limit, too_many_attempts
from .views import _get_profile_or_404

DAY = 24 * 3600


def _owned_page_or_403(request, profile_type, slug):
    page = _get_profile_or_404(profile_type, slug)
    if page.user_id != request.user.pk:
        raise PermissionDenied
    return page


def _render_list(request, profile_type, page):
    is_owner = page.user_id == request.user.pk
    return render(request, "includes/_manager_list.html", {
        "page": page,
        "profile_type": profile_type,
        "is_owner": is_owner,
        "managers": page.managers.select_related("profile").order_by("username") if is_owner else [],
        "sent": invitations.sent_for(page) if is_owner else [],
    })


@login_required
def manager_list(request, profile_type, slug):
    page = _get_profile_or_404(profile_type, slug)
    if not page.can_be_edited_by(request.user):
        raise PermissionDenied
    return _render_list(request, profile_type, page)


@login_required
def invite_manager(request, profile_type, slug):
    page = _owned_page_or_403(request, profile_type, slug)
    # Until an admin has approved the page, its name could be anything, and
    # the invitation emails it to people who may not know us.
    if not page.is_published:
        raise PermissionDenied
    form = ManagerInviteForm(request.POST or None, page=page)
    if request.method == "POST" and form.is_valid():
        email = form.cleaned_data["email"]
        if too_many_attempts("invite-manager", request.user.pk, effective_limit(request.user, 10, 3), DAY):
            form.add_error("email", "You've sent several invitations today. Please try again tomorrow.")
        elif too_many_attempts("invite-manager-to", email, 3, DAY):
            form.add_error("email", "We can't send more invitations to this address today.")
        else:
            invitations.invite(page, email)
            return _render_list(request, profile_type, page)
    return render_inline_form(request, "includes/_manager_invite_form.html", {
        "form": form, "page": page, "profile_type": profile_type,
    })


@login_required
@require_POST
def cancel_invitation(request, profile_type, slug, pk):
    page = _owned_page_or_403(request, profile_type, slug)
    # A declined one stays until it expires, or the owner could ask again.
    page.manager_invitations.filter(pk=pk, status=ManagerInvitation.Status.PENDING).delete()
    return _render_list(request, profile_type, page)


@login_required
@require_POST
def remove_manager(request, profile_type, slug, user_id):
    page = _owned_page_or_403(request, profile_type, slug)
    manager = get_object_or_404(page.managers, pk=user_id)
    page.managers.remove(manager)
    notify_manager_change(page, manager, None, f"You no longer help manage \"{page}\".")
    return _render_list(request, profile_type, page)


@login_required
@require_POST
def leave_page(request, profile_type, slug):
    page = _get_profile_or_404(profile_type, slug)
    get_object_or_404(page.managers, pk=request.user.pk)
    page.managers.remove(request.user)
    if page.user:
        notify_manager_change(
            page, page.user, request.user,
            f"{request.user.profile.get_display_name()} no longer helps manage \"{page}\".",
        )
    messages.success(request, f"You no longer help manage {page}.")
    return redirect("notifications")


def manager_invitation(request, pk):
    """Where an invitation's email leads, with or without an account."""
    invitation = invitations.find_open(pk)
    mine = bool(
        invitation and request.user.is_authenticated and invitations.is_for(invitation, request.user))

    if request.method == "POST" and mine:
        page = invitation.page
        if "accept" in request.POST:
            invitations.accept(invitation, request.user)
            messages.success(request, f"You now help manage {page}.")
            # Both kinds of page name their edit view the same way.
            return redirect(f"{page._meta.app_label}:edit", slug=page.slug)
        if "decline" in request.POST:
            invitations.decline(invitation)
            messages.success(request, f"You declined the invitation to help manage {page}.")
            return redirect("notifications")

    return render(request, "core/manager_invitation.html", {
        "invitation": invitation, "mine": mine,
    }, status=200 if invitation else 404)
