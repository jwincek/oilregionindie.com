"""Fan pages, friend links, and friend requests. See friends.py for the rules."""

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods, require_POST

from . import friends
from .blocks import toggle_block
from .models import UserProfile


def member_or_404(pk):
    return get_object_or_404(UserProfile.objects.select_related("user"), pk=pk)


@login_required
@never_cache
@require_http_methods(["GET", "POST"])
def add_friend(request, code):
    """Where a friend link leads. Opening it does nothing until they press the button."""
    profile = get_object_or_404(UserProfile.objects.select_related("user"), friend_code=code)
    if profile.user == request.user:
        messages.info(request, "That's your own link. Send it to a friend.")
        return redirect("friends")
    if not friends.reachable(profile, request.user):
        raise Http404
    if request.method == "POST":
        messages.success(request, friends.ask(request.user, profile.user))
        return redirect("friends")
    return render(request, "core/add_friend.html", {
        "member": profile, "already": friends.are_friends(request.user, profile.user)})


@login_required
@require_POST
def new_friend_link(request):
    friends.new_friend_code(request.user.profile)
    messages.success(request, "You have a new link. The old one no longer works.")
    return redirect("friends")


@login_required
@require_POST
def change_friend(request, pk):
    """Ask, accept, decline, or remove, from a fan page or the list of friends."""
    profile = member_or_404(pk)
    other, action = profile.user, request.POST.get("action")
    if action == "ask":
        if other == request.user or not friends.can_see_page(request.user, profile):
            raise Http404
        messages.success(request, friends.ask(request.user, other))
        return redirect("member_page", pk=pk)
    if action == "accept":
        if friends.reachable(profile, request.user) and friends.accept(request.user, other):
            messages.success(request, f"You and {profile.get_display_name()} are now friends.")
    elif action == "decline":
        friends.decline(request.user, other)
    elif action == "remove":
        friends.remove(request.user, other)
    else:
        raise Http404
    return redirect("friends")


@login_required
@require_POST
def block_member(request, pk):
    """Block or unblock a member. Only from a page they can see, or one they blocked."""
    profile = member_or_404(pk)
    mine = request.user.profile.has_blocked(profile.user)
    asked = friends.requests_to(request.user).filter(from_user=profile.user).exists()
    if profile.user == request.user or not (mine or asked or friends.can_see_page(request.user, profile)):
        raise Http404
    toggle_block(request.user, profile.user)
    if mine:
        messages.success(request, f"You unblocked {profile.get_display_name()}.")
        return redirect("friends")
    messages.success(request, f"You blocked {profile.get_display_name()}.")
    return redirect(reverse("member_page", args=[pk]))
