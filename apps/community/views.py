from datetime import timedelta

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db.models import Prefetch
from django.http import HttpResponseForbidden
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_GET, require_POST

from apps.core.blocks import is_blocked_between
from apps.core.forms import first_error
from apps.core.models import Notification
from apps.core.paging import paginate
from apps.core.throttle import (
    effective_limit, is_duplicate, notify_once, time_to_wait,
)

from .forms import CommunityPostForm, ReplyForm
from .models import CommunityPost, Tag

# Feed-spam guards (issue #86). New accounts get the stricter cap.
POST_WINDOW = timedelta(minutes=5)
POST_LIMIT, POST_LIMIT_NEW = 5, 3
REPLY_LIMIT, REPLY_LIMIT_NEW = 10, 8
DUP_WINDOW = timedelta(minutes=30)


@require_GET
def index(request):
    """Community post listing with filtering."""
    posts = CommunityPost.visible().filter(parent__isnull=True).select_related(
        "author__profile"
    ).prefetch_related("tags", Prefetch("replies", CommunityPost.visible()))

    post_type = request.GET.get("type")
    if post_type:
        posts = posts.filter(post_type=post_type)

    tag_slug = request.GET.get("tag")
    if tag_slug:
        posts = posts.filter(tags__slug=tag_slug)

    query = request.GET.get("q")
    if query:
        from django.db.models import Q
        posts = posts.filter(Q(title__icontains=query) | Q(body__icontains=query))

    tags = Tag.objects.all()

    template = "community/_post_list.html" if request.htmx else "community/index.html"

    return render(request, template, {
        "posts": paginate(request, posts),
        "tags": tags,
        "post_types": CommunityPost.PostType.choices,
        "current_type": post_type,
        "current_tag": tag_slug,
        "query": query or "",
    })


@require_GET
def detail(request, pk):
    """Post detail with replies."""
    return _render_detail(request, pk, ReplyForm())


def _render_detail(request, pk, reply_form):
    post = get_object_or_404(
        CommunityPost.visible().select_related("author__profile").prefetch_related(
            "tags",
            Prefetch("replies", CommunityPost.visible().select_related("author__profile")),
        ),
        pk=pk,
        parent__isnull=True,
    )
    user_liked = (
        request.user.is_authenticated
        and post.liked_by.filter(pk=request.user.pk).exists()
    )

    return render(request, "community/detail.html", {
        "post": post,
        "reply_form": reply_form if request.user.is_authenticated else None,
        "user_liked": user_liked,
    })


@login_required
def create(request):
    """Create a new community post."""
    if request.method == "POST":
        form = CommunityPostForm(request.POST)
        if form.is_valid():
            body = form.cleaned_data["body"]
            limit = effective_limit(request.user, POST_LIMIT, POST_LIMIT_NEW)
            if wait := time_to_wait(CommunityPost, POST_WINDOW, limit,
                                    author=request.user, parent__isnull=True):
                messages.error(
                    request, f"You've posted a lot in a short time. You can post this in {wait}. It's still in the form below.")
                return render(request, "community/post_form.html", {"form": form})
            if is_duplicate(CommunityPost, DUP_WINDOW, author=request.user,
                            parent__isnull=True, body=body):
                messages.error(request, "That's a duplicate of something you just posted.")
                return render(request, "community/post_form.html", {"form": form})
            post = form.save(commit=False)
            post.author = request.user
            post.save()
            form.save_m2m()
            messages.success(request, "Post published.")
            return redirect("community:detail", pk=post.pk)
    else:
        form = CommunityPostForm()

    return render(request, "community/post_form.html", {"form": form})


@login_required
def edit(request, pk):
    """Edit an existing post (author only)."""
    post = get_object_or_404(CommunityPost, pk=pk, parent__isnull=True)

    if post.author != request.user:
        return HttpResponseForbidden()

    if request.method == "POST":
        form = CommunityPostForm(request.POST, instance=post)
        if form.is_valid():
            form.save()
            messages.success(request, "Post updated.")
            return redirect("community:detail", pk=post.pk)
    else:
        form = CommunityPostForm(instance=post)

    return render(request, "community/post_form.html", {"form": form, "post": post})


@login_required
@require_POST
def delete(request, pk):
    """Delete a post (author only)."""
    post = get_object_or_404(CommunityPost, pk=pk)

    if post.author != request.user:
        return HttpResponseForbidden()

    post.delete()
    messages.info(request, "Post deleted.")

    # If it was a reply, go back to the parent; otherwise go to index
    if post.parent:
        return redirect("community:detail", pk=post.parent.pk)
    return redirect("community:index")


@login_required
@require_POST
def reply(request, pk):
    """Add a reply to a post."""
    parent = get_object_or_404(CommunityPost.visible(), pk=pk, parent__isnull=True)

    form = ReplyForm(request.POST)
    if form.is_valid():
        body = form.cleaned_data["body"]
        limit = effective_limit(request.user, REPLY_LIMIT, REPLY_LIMIT_NEW)
        if wait := time_to_wait(CommunityPost, POST_WINDOW, limit,
                                author=request.user, parent__isnull=False):
            messages.error(
                request, f"You've replied a lot in a short time. You can send this in {wait}. It's still in the form below.")
            return _render_detail(request, pk, form)
        if is_duplicate(CommunityPost, DUP_WINDOW, author=request.user,
                        parent=parent, body=body):
            messages.error(request, "You already posted that reply.")
            return redirect("community:detail", pk=parent.pk)
        reply_post = form.save(commit=False)
        reply_post.author = request.user
        reply_post.parent = parent
        reply_post.post_type = parent.post_type
        reply_post.save()

        # Notify the original post author (unless a block is in effect)
        if parent.author != request.user and not is_blocked_between(request.user, parent.author):
            display_name = request.user.profile.get_display_name()
            Notification.objects.create(
                recipient=parent.author,
                actor=request.user,
                notification_type=Notification.NotificationType.REPLY,
                message=f"{display_name} replied to your post{': ' + parent.title if parent.title else ''}",
                url=f"/community/{parent.pk}/",
            )
    else:
        messages.error(request, f"Your reply wasn't posted. {first_error(form)}")
        return _render_detail(request, pk, form)  # with what they typed

    return redirect("community:detail", pk=parent.pk)


@login_required
@require_POST
def toggle_like(request, pk):
    """Like or unlike a community post."""
    post = get_object_or_404(CommunityPost.visible(), pk=pk)

    if post.liked_by.filter(pk=request.user.pk).exists():
        post.liked_by.remove(request.user)
        liked = False
    else:
        post.liked_by.add(request.user)
        liked = True
        # Notify the post author (not yourself, and not across a block)
        if post.author != request.user and not is_blocked_between(request.user, post.author):
            display_name = request.user.profile.get_display_name()
            notify_once(
                recipient=post.author,
                actor=request.user,
                notification_type=Notification.NotificationType.LIKE,
                message=f"{display_name} liked your post{': ' + post.title if post.title else ''}",
                url=f"/community/{post.pk}/",
            )

    if request.htmx:
        return render(request, "community/_like_button.html", {
            "post": post,
            "liked": liked,
        })
    # Redirect to parent post if this is a reply
    target_pk = post.parent.pk if post.parent else post.pk
    return redirect("community:detail", pk=target_pk)
