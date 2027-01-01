from urllib.parse import urlsplit, urlunsplit

from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.http import Http404, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from .blocks import is_blocked_between
from .forms import FeedbackForm, ProfileAvailabilityForm, TakedownForm
from .inline_forms import render_inline_form
from .models import (
    Feedback, ModerationEvent, Notification, Report, UserProfile,
)
from .notifications import notify_admin_feedback, notify_admin_takedown
from .profile_types import all_profile_types, get_profile_type
from .request_ip import client_ip
from .site_url import site_url
from .signals import CAME_FROM
from .throttle import effective_limit, notify_once, too_many_attempts, too_many_recent


def suspended(request):
    """Page shown to suspended users."""
    return render(request, "core/suspended.html")


@login_required
def welcome(request):
    """Post-signup interstitial — let the user choose what to do next."""
    # If user already has a creator profile, send them to edit
    if get_profile_type("creator").model.objects.filter(user=request.user).exists():
        return redirect("creators:edit")

    from .manager_invitations import invitations_for
    return render(request, "core/welcome.html", {
        "invitations": invitations_for(request.user),
        "came_from": request.session.get(CAME_FROM),
    })


# ---------------------------------------------------------------------------
# Profiles of any registered type
# ---------------------------------------------------------------------------


def _get_profile_or_404(profile_type, slug, **filters):
    """The profile with this slug, for a type key such as "creator"."""
    kind = get_profile_type(profile_type)
    if kind is None:
        raise Http404
    return get_object_or_404(kind.model, slug=slug, **filters)


# ---------------------------------------------------------------------------
# Follow / Unfollow
# ---------------------------------------------------------------------------


@login_required
@require_POST
def follow_creator(request, slug):
    """Follow or unfollow a creator profile."""
    creator = _get_profile_or_404("creator", slug, publish_status="published")
    return _toggle_follow(request, "creator", creator, followed="you")


@login_required
@require_POST
def follow_venue(request, slug):
    """Follow or unfollow a venue profile."""
    venue = _get_profile_or_404("venue", slug, publish_status="published")
    return _toggle_follow(request, "venue", venue, followed=str(venue))


def _toggle_follow(request, profile_type, target, followed):
    """Follow or unfollow ``target``. ``followed`` is how the owner's
    notification refers to it: "Ann started following <followed>"."""
    if target.user and is_blocked_between(request.user, target.user):
        return redirect(target.get_absolute_url())
    profile = request.user.profile
    follows = getattr(profile, get_profile_type(profile_type).follow_field)

    if follows.filter(pk=target.pk).exists():
        follows.remove(target)
        following = False
    else:
        follows.add(target)
        following = True
        if target.user:  # unclaimed profiles have no owner to notify
            notify_once(
                recipient=target.user,
                actor=request.user,
                notification_type=Notification.NotificationType.FOLLOW,
                message=f"{profile.get_display_name()} started following {followed}",
                url=target.get_absolute_url(),
            )

    if request.htmx:
        return render(request, "includes/_follow_button.html", {
            "target": target,
            "following": following,
            "follow_url_name": f"follow_{profile_type}",
        })
    return redirect(target.get_absolute_url())


# ---------------------------------------------------------------------------
# Blocking (issue #89)
# ---------------------------------------------------------------------------


def _toggle_block(request, owner):
    """Block or unblock a target user; returns True if now blocked. Blocking
    also drops any follow edges between the two so the block takes hold."""
    profile = request.user.profile
    if profile.blocked_users.filter(pk=owner.pk).exists():
        profile.blocked_users.remove(owner)
        ModerationEvent.log(
            ModerationEvent.EventType.USER_UNBLOCKED,
            actor=request.user, target=owner.get_username(),
        )
        return False
    profile.blocked_users.add(owner)
    _sever_follows(request.user, owner)
    ModerationEvent.log(
        ModerationEvent.EventType.USER_BLOCKED,
        actor=request.user, target=owner.get_username(),
    )
    return True


def _sever_follows(user_a, user_b):
    """Remove any follow relationships between two users, both directions."""
    for kind in all_profile_types():
        for follower, owner in ((user_a, user_b), (user_b, user_a)):
            follows = getattr(follower.profile, kind.follow_field)
            follows.remove(*kind.model.objects.filter(user=owner))


@login_required
@require_POST
def block_creator(request, slug):
    """Block or unblock the owner of a creator profile."""
    return _block_profile_owner(request, "creator", slug)


@login_required
@require_POST
def block_venue(request, slug):
    """Block or unblock the owner of a venue profile."""
    return _block_profile_owner(request, "venue", slug)


def _block_profile_owner(request, profile_type, slug):
    target = _get_profile_or_404(profile_type, slug, publish_status="published")
    if not target.user or target.user == request.user:
        raise Http404
    blocked = _toggle_block(request, target.user)
    if request.htmx:
        return render(request, "includes/_block_button.html", {
            "target": target, "blocked": blocked,
            "block_url_name": f"block_{profile_type}",
        })
    return redirect(target.get_absolute_url())


# ---------------------------------------------------------------------------
# Availability management (HTMX)
# ---------------------------------------------------------------------------


def _get_availability_context(profile, profile_type):
    """Build context for availability HTMX partials."""
    return {
        "profile": profile,
        "availabilities": profile.availabilities.select_related("availability_type").all(),
        "profile_type": profile_type,
    }


@login_required
def availability_list(request, profile_type, slug):
    """List availability flags for a profile (HTMX partial)."""
    profile = _get_editable_profile(request, profile_type, slug)
    if profile is None:
        from django.http import HttpResponseForbidden
        return HttpResponseForbidden()
    return render(request, "includes/_availability_list.html",
                  _get_availability_context(profile, profile_type))


@login_required
def add_availability(request, profile_type, slug):
    """Add an availability flag via HTMX."""
    profile = _get_editable_profile(request, profile_type, slug)
    if profile is None:
        from django.http import HttpResponseForbidden
        return HttpResponseForbidden()

    if request.method == "POST":
        form = ProfileAvailabilityForm(request.POST, profile=profile, profile_type=profile_type)
        if form.is_valid():
            avail = form.save(commit=False)
            setattr(avail, profile_type, profile)
            avail.save()
            return render(request, "includes/_availability_list.html",
                          _get_availability_context(profile, profile_type))
    else:
        form = ProfileAvailabilityForm(profile_type=profile_type)

    return render_inline_form(request, "includes/_availability_form.html", {
        "form": form,
        "profile": profile,
        "profile_type": profile_type,
    })


@login_required
def edit_availability(request, profile_type, slug, pk):
    """Edit an availability flag via HTMX."""
    profile = _get_editable_profile(request, profile_type, slug)
    if profile is None:
        from django.http import HttpResponseForbidden
        return HttpResponseForbidden()
    avail = get_object_or_404(profile.availabilities, pk=pk)

    if request.method == "POST":
        form = ProfileAvailabilityForm(
            request.POST, instance=avail, profile=profile, profile_type=profile_type)
        if form.is_valid():
            form.save()
            return render(request, "includes/_availability_list.html",
                          _get_availability_context(profile, profile_type))
    else:
        form = ProfileAvailabilityForm(instance=avail, profile_type=profile_type)

    return render_inline_form(request, "includes/_availability_form.html", {
        "form": form,
        "profile": profile,
        "profile_type": profile_type,
        "avail": avail,
    })


@login_required
@require_POST
def delete_availability(request, profile_type, slug, pk):
    """Remove an availability flag via HTMX."""
    profile = _get_editable_profile(request, profile_type, slug)
    if profile is None:
        from django.http import HttpResponseForbidden
        return HttpResponseForbidden()
    avail = get_object_or_404(profile.availabilities, pk=pk)
    avail.delete()
    return render(request, "includes/_availability_list.html",
                  _get_availability_context(profile, profile_type))


def _get_editable_profile(request, profile_type, slug):
    """Get a profile the user can edit, or None if they can't."""
    profile = _get_profile_or_404(profile_type, slug)
    if not profile.can_be_edited_by(request.user):
        return None
    return profile


# ---------------------------------------------------------------------------
# Notifications
# ---------------------------------------------------------------------------


@login_required
def notification_inbox(request):
    """Show all notifications for the current user."""
    from .manager_invitations import invitations_for

    # Load them first, so the page can still show which ones are new.
    notifications = list(request.user.notifications.all()[:50])
    unread = request.user.notifications.filter(is_read=False)
    unread_count = unread.count()
    unread.update(is_read=True)

    return render(request, "core/notifications.html", {
        "notifications": notifications,
        "unread_count": unread_count,
        "invitations": invitations_for(request.user),
    })


@login_required
@require_POST
def mark_all_read(request):
    """Mark all notifications as read."""
    request.user.notifications.filter(is_read=False).update(is_read=True)
    if request.htmx:
        return HttpResponse("")
    return redirect("notifications")


# ---------------------------------------------------------------------------
# Account preferences
# ---------------------------------------------------------------------------


@login_required
def preferences(request):
    """User preferences — digest settings, etc."""
    from django.contrib import messages

    profile = request.user.profile

    if request.method == "POST":
        profile.email_digest = "email_digest" in request.POST
        profile.save(update_fields=["email_digest", "updated_at"])
        messages.success(request, "Preferences saved.")
        return redirect("preferences")

    from apps.core.account_deletion import owned_pages
    shared_pages, other_pages = owned_pages(request.user)
    return render(request, "core/preferences.html", {
        "profile": profile, "shared_pages": shared_pages, "other_pages": other_pages,
    })


@login_required
@require_POST
def delete_account(request):
    """
    Delete the current user's account and all associated data, except pages
    they hand to another manager.
    """
    from django.contrib.auth import logout as auth_logout
    from django.contrib import messages as msg

    confirmation = request.POST.get("confirm", "")
    if confirmation != "DELETE":
        msg.error(request, 'Please type "DELETE" to confirm account deletion.')
        return redirect("preferences")

    from apps.core.account_deletion import (
        account_closing, deletion_problem, hand_over, owned_pages, read_choices,
    )
    from apps.core.manager_invitations import forget_invitations_to
    from apps.core.notifications import notify_page_handed_over
    problem = deletion_problem(request.user)
    if problem:
        msg.error(request, problem)
        return redirect("preferences")

    user = request.user
    user_pk = user.pk
    with transaction.atomic():
        choices = read_choices(owned_pages(user)[0], request.POST)
        if choices is None:
            msg.error(
                request,
                "Your account wasn't deleted. Choose what happens to each page that other people help manage.",
            )
            return redirect("preferences")
        handed_over = [page for page, new_owner in choices if new_owner]
        for page, new_owner in choices:
            if new_owner:
                hand_over(page, new_owner)
        forget_invitations_to(user)
        account_closing.send(sender=type(user), user=user)
        auth_logout(request)
        user.delete()
    for page in handed_over:
        notify_page_handed_over(page)
    # Erasure must be real: purge the user's routine change-history too
    # (issue #93). The durable ModerationEvent record is intentionally kept.
    from apps.core.tasks import purge_user_history
    purge_user_history(user_pk)

    return render(request, "core/account_deleted.html", {"handed_over": handed_over})


@login_required
def delete_page(request, profile_type, slug):
    """Delete one of the user's own pages, after they type DELETE."""
    from django.contrib import messages
    from .account_deletion import page_deletion_problem
    from .notifications import notify_page_deleted
    from .tasks import purge_page_history

    page = _get_profile_or_404(profile_type, slug)
    if page.user_id != request.user.pk:
        raise PermissionDenied

    problem = page_deletion_problem(page)
    wrong_word = False
    if request.method == "POST" and not problem:
        if request.POST.get("confirm", "").strip() == "DELETE":
            name, model, pk = str(page), type(page), page.pk
            managers = list(page.managers.filter(is_active=True))
            with transaction.atomic():
                page.delete()
                purge_page_history(model, pk)
                notify_page_deleted(name, managers)
            messages.success(request, f"{name} was deleted.")
            return redirect("preferences")
        wrong_word = True

    return render(request, "core/delete_page.html", {
        "page": page,
        "profile_type": profile_type,
        "problem": problem,
        "wrong_word": wrong_word,
        "managers": page.managers.filter(is_active=True).select_related("profile"),
    })


# ---------------------------------------------------------------------------
# Reporting
# ---------------------------------------------------------------------------


@login_required
@require_POST
def report_content(request):
    """Submit a report about problematic content."""
    from django.contrib import messages as msg

    content_type = request.POST.get("content_type", "")
    content_id = request.POST.get("content_id", "")[:200]
    content_url = request.POST.get("content_url", "")
    reason = request.POST.get("reason", "").strip()

    # content_url comes from the form, so only follow it within this site.
    # A value that isn't a full address or path would be taken for a view name.
    return_to = "/"
    if content_url.startswith(("/", "http")) and url_has_allowed_host_and_scheme(
        content_url, allowed_hosts={request.get_host()},
        require_https=request.is_secure(),
    ):
        return_to = content_url

    if content_type not in Report.ContentType.values:
        content_type = ""
    if not reason or not content_type or not content_id:
        msg.error(request, "Please provide a reason for your report.")
        return redirect(return_to)
    if len(reason) > 5000:
        msg.error(request, "That's too long to send. Please keep it under 5,000 characters.")
        return redirect(return_to)

    from datetime import timedelta
    if too_many_recent(Report, timedelta(hours=1),
                       effective_limit(request.user, 10, 5),
                       reporter=request.user):
        msg.error(request, "You've submitted several reports recently. Please wait before submitting more.")
        return redirect(return_to)

    Report.objects.create(
        reporter=request.user,
        content_type=content_type,
        content_id=content_id,
        content_url=content_url[:500],
        reason=reason,
    )
    ModerationEvent.log(
        ModerationEvent.EventType.REPORT_FILED,
        actor=request.user, target=f"{content_type}:{content_id}",
        detail=reason[:500],
    )

    # Notify admins
    from apps.core.notifications import notify_admin_profile_submitted
    from django.conf import settings as conf
    from django.core.mail import send_mail

    admin_emails = [email for _, email in getattr(conf, "ADMINS", [])]
    if admin_emails:
        site_name = getattr(conf, "WAGTAIL_SITE_NAME", "Oil Region Creative Hub")
        # content_url comes from the form. Only a real path is safe to join to
        # our domain: "@evil.com" would turn it into a link to evil.com.
        link = site_url(content_url) if content_url.startswith("/") else content_url
        send_mail(
            subject=f"[{site_name}] New {content_type} report",
            message=f"A {content_type} has been reported.\n\nReason: {reason}\n\nURL: {link}",
            from_email=None,
            recipient_list=admin_emails,
            fail_silently=True,
        )

    msg.success(request, "Thank you. Your report has been submitted and will be reviewed.")
    return redirect(return_to)


# ---------------------------------------------------------------------------
# Feedback form
# ---------------------------------------------------------------------------


@require_http_methods(["GET", "POST"])
def submit_feedback(request):
    """
    The feedback form, for the button on every page (HTMX) and for the
    feedback page, which posts it normally.
    """
    from django.contrib import messages as msg

    if request.method == "GET":
        if not request.htmx:
            return redirect("/feedback/")
        return render(request, "core/_feedback_form.html", {"form": FeedbackForm(user=request.user)})

    data = request.POST.copy()
    if data.get("feedback_type") not in Feedback.Kind.values:
        data["feedback_type"] = Feedback.Kind.GENERAL
    form = FeedbackForm(data, user=request.user)

    # Anyone can use this form, and each message emails the admins. Signed-in
    # testers may be at the same venue, so they aren't counted by address.
    if form.is_valid():
        if request.user.is_authenticated:
            who, limit = f"user-{request.user.pk}", effective_limit(request.user, 30, 15)
        else:
            who, limit = client_ip(request), 5
        if too_many_attempts("feedback", who, limit, 3600):
            form.add_error(None, "You've sent several messages recently. Please wait a while before sending more.")

    if not form.is_valid():
        if request.htmx:
            return render(request, "core/_feedback_form.html", {"form": form})
        for errors in form.errors.values():
            for error in errors:
                msg.error(request, error)
        return redirect("/feedback/")

    feedback = form.save(commit=False)
    feedback.kind = form.cleaned_data["feedback_type"]
    feedback.reporter = request.user if request.user.is_authenticated else None
    feedback.browser = request.META.get("HTTP_USER_AGENT", "")[:300]
    feedback.version = settings.HUB_VERSION[:50]
    feedback.save()
    form.save_m2m()
    notify_admin_feedback(feedback)

    if request.htmx:
        return render(request, "core/_feedback_thanks.html")
    msg.success(request, "Thank you for your feedback!")
    return redirect("/feedback/")


# ---------------------------------------------------------------------------
# Non-consensual profile removal (issue #90)
# ---------------------------------------------------------------------------


def request_removal(request, profile_type, slug):
    """
    Anonymous-capable removal request for an unclaimed (admin-seeded)
    profile — a real person who never consented to being listed. Mirrors
    the anonymous feedback flow: stores a Report for the admin queue and
    emails admins, who verify and suppress. No account required (issue #90).
    """
    from django.contrib import messages as msg

    # Only what is public can need taking down, and a draft's name is private.
    profile = _get_profile_or_404(profile_type, slug, publish_status="published")
    name, url = str(profile), profile.get_absolute_url()

    if request.method != "POST":
        return render(request, "core/request_removal.html", {
            "profile_type": profile_type, "profile_slug": slug, "profile_name": name,
        })

    # Honeypot: bots fill hidden fields. Pretend success, drop silently.
    if request.POST.get("website"):
        msg.success(request, "Thank you. Your request has been submitted and will be reviewed.")
        return redirect(url)

    if too_many_attempts("removal", client_ip(request), 5, 3600):
        msg.error(request, "You've submitted several removal requests recently. Please wait before submitting more.")
        return redirect(url)

    reason = request.POST.get("reason", "").strip()
    email = request.POST.get("email", "").strip()
    if not reason:
        msg.error(request, "Please tell us briefly why this listing should be removed.")
        return redirect(request.path)

    sender = email or (request.user.email if request.user.is_authenticated else "anonymous")
    Report.objects.create(
        reporter=request.user if request.user.is_authenticated else None,
        content_type="profile",
        content_id=slug,
        content_url=url,
        reason=f"[REMOVAL REQUEST] {profile_type}: {name}\n\n{reason}\n\nFrom: {sender}",
    )
    ModerationEvent.log(
        ModerationEvent.EventType.REMOVAL_REQUESTED,
        actor=request.user, target=f"{profile_type}:{slug}", detail=reason[:500],
    )

    from django.conf import settings as conf
    from django.core.mail import send_mail
    admin_emails = [e for _, e in getattr(conf, "ADMINS", [])]
    if admin_emails:
        site_name = getattr(conf, "WAGTAIL_SITE_NAME", "Oil Region Creative Hub")
        send_mail(
            subject=f"[{site_name}] Removal request: {name}",
            message=(
                f"A removal request was submitted for {profile_type} '{name}' ({site_url(url)}).\n\n"
                f"Reason: {reason}\n\nFrom: {sender}"
            ),
            from_email=None,
            recipient_list=admin_emails,
            fail_silently=True,
        )

    msg.success(request, "Thank you. Your request has been submitted and an admin will review it.")
    return redirect(url)


def _local_path(address, host):
    """"https://<our host>/x" as "/x", so that admins can click it."""
    try:
        parts = urlsplit(address if "://" in address else f"https://{address}")
        if parts.netloc.lower() == host.lower():
            return urlunsplit(("", "", parts.path or "/", parts.query, parts.fragment))
    except ValueError:
        pass
    return address


@require_http_methods(["GET", "POST"])
def request_takedown(request):
    """
    Ask for any content to be removed, without an account. The law gives us
    48 hours for intimate images, so these go to the admins at once.

    Nothing here drops a request silently, as a honeypot would.
    """
    from django.contrib import messages as msg

    if request.method == "GET":
        page = request.GET.get("page", "")
        # Filled in by the Report links, which only ever point at this site.
        initial = {"location": request.build_absolute_uri(page)} if (
            url_has_allowed_host_and_scheme(page, allowed_hosts=None)
            and page.startswith("/")) else {}
        return render(request, "core/request_takedown.html", {"form": TakedownForm(initial=initial)})

    form = TakedownForm(request.POST)
    if form.is_valid() and too_many_attempts("takedown", client_ip(request), 10, 3600):
        form.add_error(None, "We've had several requests from your connection recently. "
                             "Please wait an hour, or email us instead.")
    if not form.is_valid():
        return render(request, "core/request_takedown.html", {"form": form})

    data = form.cleaned_data
    kind = dict(form.KINDS)[data["kind"]]
    urgent = data["kind"] == form.INTIMATE
    confirmed = [form.fields[f].label for f in ("good_faith", "authorized") if data[f]]
    first_page = _local_path(data["location"].split()[0], request.get_host())[:500]
    report = Report.objects.create(
        reporter=request.user if request.user.is_authenticated else None,
        content_type=Report.ContentType.REMOVAL,
        content_id=data["kind"],
        content_url=first_page,
        reason="\n\n".join(filter(None, [
            f"{'[REMOVE WITHIN 48 HOURS] ' if urgent else ''}{kind}",
            f"Where: {data['location']}",
            data["details"],
            f"Name: {data['name'] or 'not given'}\nEmail: {data['email'] or 'not given'}",
            "Confirmed: " + " ".join(confirmed) if confirmed else "",
        ])),
    )
    # This log is kept for good, so it doesn't repeat anything personal.
    ModerationEvent.log(
        ModerationEvent.EventType.REMOVAL_REQUESTED, target=f"report:{report.pk}", detail=kind,
    )
    notify_admin_takedown(report, urgent)

    msg.success(request, (
        "Thank you. We've received your request and will act on it within 48 hours." if urgent
        else "Thank you. We've received your request and will review it."))
    return redirect("request_takedown")


@login_required
@require_POST
def request_claim(request, profile_type, slug):
    """
    A logged-in user asserts an unclaimed (admin-seeded) profile is
    theirs. Phase A of the claim flow: notify the admins, who verify
    the person and assign ownership in the Django admin. Self-serve
    verification is deliberately deferred (issue #19).
    """
    from django.conf import settings as conf
    from django.contrib import messages
    from django.core.mail import send_mail

    profile = _get_profile_or_404(
        profile_type, slug, user__isnull=True, publish_status="published",
    )
    name = str(profile)

    reason = f"[CLAIM REQUEST] {profile_type}: {name}"
    if Report.objects.filter(
        reporter=request.user, content_type="profile", content_id=slug,
        reason__startswith=reason, status=Report.Status.PENDING,
    ).exists():
        messages.info(request, "You've already asked to claim this profile. We'll email you when it's done.")
        return redirect(profile.get_absolute_url())

    if too_many_attempts("claim", request.user.pk, 5, 3600):
        messages.error(request, "You've sent several claim requests recently. Please wait before sending more.")
        return redirect(profile.get_absolute_url())

    # An account can hold only one personal profile, so the admin has to know.
    own = profile.profile_in_the_way(request.user)
    own_note = (
        f"They already have a personal profile, {own} ({site_url(own.get_absolute_url())}). "
        f"An account can only have one, so agree with them which to keep.\n\n"
        if own else ""
    )
    Report.objects.create(
        reporter=request.user, content_type="profile", content_id=slug,
        content_url=profile.get_absolute_url(),
        reason=(
            f"{reason}\n\n{request.user.username} ({request.user.email}) says this profile is theirs.\n"
            f"Claim contact on file: {profile.claim_contact_email or '(none)'}\n\n{own_note}"
        ).strip(),
    )

    admin_emails = [email for _, email in getattr(conf, "ADMINS", [])]
    site_name = getattr(conf, "WAGTAIL_SITE_NAME", "Oil Region Creative Hub")
    if admin_emails:
        send_mail(
            subject=f"[{site_name}] Claim request: {name}",
            message=(
                f"{request.user.username} ({request.user.email}) says the "
                f"{profile_type} profile \"{name}\" is theirs.\n\n"
                f"Profile: {site_url(profile.get_absolute_url())}\n"
                f"Claim contact on file: {profile.claim_contact_email or '(none)'}\n\n"
                f"{own_note}"
                f"To approve: verify it's really them, then set the profile's "
                f"user to their account in the Django admin."
            ),
            from_email=None,
            recipient_list=admin_emails,
            fail_silently=True,
        )
    messages.success(
        request,
        "Thanks — we'll verify and connect this profile to your account. "
        "You'll get an email when it's done.",
    )
    return redirect(profile.get_absolute_url())


@login_required
@require_GET
def geocode_search(request):
    """JSON endpoint powering the coordinate pickers' search box (admin and
    owner-facing). POI-aware (see geocoding.search_candidates). Login-only —
    it proxies public geocoding data, and both the admin form and a profile
    owner's edit form need it."""
    from apps.core.geocoding import search_candidates
    # The geocoding services can cut off the whole site for overuse.
    if too_many_attempts("geocode", request.user.pk, 60, 600):
        return JsonResponse({"results": []})
    return JsonResponse({"results": search_candidates(request.GET.get("q", ""))})
