from datetime import timedelta

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import Http404, HttpResponseForbidden
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from apps.core.paging import paginate
from apps.core.site_url import site_url
from apps.core.throttle import effective_limit, is_duplicate, too_many_recent

from .models import Opportunity
from .opportunities import submit
from .opportunity_forms import OpportunityForm

WINDOW = timedelta(days=1)
LIMIT, LIMIT_NEW = 10, 3
ROUNDUP_SIZE = 5


def _share_text(opportunity):
    """A ready-written post, for people to paste into a Facebook group."""
    lines = [opportunity.title, f"{opportunity.get_kind_display()} from {opportunity.organization}, {opportunity.area}", ""]
    lines += [f"Pay: {opportunity.pay_summary}", f"Cost: {opportunity.fee_summary}",
              f"Last day to apply: {opportunity.deadline_text}", "",
              f"Details: {site_url(opportunity.get_absolute_url())}"]
    return "\n".join(lines)


@require_GET
def index(request):
    """Open opportunities, the soonest deadline first."""
    opportunities = Opportunity.open()
    kind = request.GET.get("kind", "")
    if kind in Opportunity.Kind.values:
        opportunities = opportunities.filter(kind=kind)
    mine = []
    if request.user.is_authenticated:
        # So that one which is waiting, turned down, or closed can be found again.
        mine = Opportunity.objects.filter(posted_by=request.user).order_by("-created_at")[:10]
    template = "community/_opportunity_list.html" if request.htmx else "community/opportunities.html"
    return render(request, template, {
        "opportunities": paginate(request, opportunities),
        "kinds": Opportunity.Kind.choices,
        "current_kind": kind,
        "mine": mine,
    })


@require_GET
def detail(request, pk):
    opportunity = get_object_or_404(Opportunity.objects.select_related("posted_by__profile"), pk=pk)
    is_owner = request.user == opportunity.posted_by
    is_public = Opportunity.visible().filter(pk=pk).exists()
    if not is_public and not is_owner and not request.user.is_staff:
        raise Http404
    return render(request, "community/opportunity_detail.html", {
        "opportunity": opportunity,
        "is_owner": is_owner,
        "is_public": is_public,
        "post_text": _share_text(opportunity),
    })


@login_required
@require_http_methods(["GET", "POST"])
def create(request):
    form = OpportunityForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        if too_many_recent(Opportunity, WINDOW, effective_limit(request.user, LIMIT, LIMIT_NEW),
                           posted_by=request.user):
            form.add_error(None, "You've posted several today. Please add more tomorrow.")
        elif is_duplicate(Opportunity, WINDOW, posted_by=request.user, title=form.cleaned_data["title"]):
            form.add_error(None, "You already posted one with this title today.")
        else:
            opportunity = form.save(commit=False)
            submit(opportunity, request.user)
            _say_saved(request, opportunity, "Opportunity posted.")
            return redirect(opportunity)
    return render(request, "community/opportunity_form.html", {"form": form})


@login_required
@require_http_methods(["GET", "POST"])
def edit(request, pk):
    opportunity = get_object_or_404(Opportunity, pk=pk)
    if opportunity.posted_by != request.user:
        return HttpResponseForbidden()
    form = OpportunityForm(request.POST or None, instance=opportunity)
    if request.method == "POST" and form.is_valid():
        submit(form.save(commit=False), request.user)
        _say_saved(request, opportunity, "Opportunity updated.")
        return redirect(opportunity)
    return render(request, "community/opportunity_form.html", {
        "form": form,
        # The form has already changed the other one.
        "opportunity": Opportunity.objects.get(pk=pk),
    })


def _say_saved(request, opportunity, done):
    if opportunity.status == Opportunity.Status.WAITING:
        messages.info(request, "Thanks! An admin will look at it before it's public. We'll let you know.")
    else:
        messages.success(request, done)


@login_required
@require_POST
def toggle_closed(request, pk):
    """Close it before the deadline, such as when the spot is filled, or undo that."""
    opportunity = get_object_or_404(Opportunity, pk=pk)
    if opportunity.posted_by != request.user:
        return HttpResponseForbidden()
    opportunity.closed_early = not opportunity.closed_early
    opportunity.save(update_fields=["closed_early", "updated_at"])
    messages.success(request, "Marked as closed." if opportunity.closed_early else "Open again.")
    return redirect(opportunity)


@login_required
@require_POST
def delete(request, pk):
    opportunity = get_object_or_404(Opportunity, pk=pk)
    if opportunity.posted_by != request.user:
        return HttpResponseForbidden()
    opportunity.delete()
    messages.info(request, "Opportunity deleted.")
    return redirect("opportunities:index")


@login_required
@require_GET
def roundup(request):
    """A ready-written weekly post for the hub team to share."""
    if not request.user.is_staff:
        return HttpResponseForbidden()
    closing = list(Opportunity.open()[:ROUNDUP_SIZE])
    count = len(closing)
    lines = [f"{count} {'opportunity' if count == 1 else 'opportunities'} for local creators, closing soonest first:", ""]
    for item in closing:
        lines += [f"{item.title} ({item.get_kind_display().lower()})",
                  f"Pay: {item.pay_summary}. Apply by {item.deadline_text}.",
                  site_url(item.get_absolute_url()), ""]
    lines.append(f"See them all: {site_url(request.path.removesuffix('roundup/'))}")
    return render(request, "community/opportunity_roundup.html", {
        "closing": closing, "post_text": "\n".join(lines),
    })
