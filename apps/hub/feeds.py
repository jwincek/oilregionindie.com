"""
RSS feeds, and the calendar of events people can subscribe to.
"""

from datetime import timedelta

from django.conf import settings
from django.contrib.syndication.views import Feed
from django.http import HttpResponse
from django.utils import timezone
from django.views.decorators.cache import cache_control
from django.views.decorators.http import require_safe

from apps.core.site_url import site_url
from apps.events.ics import calendar_text
from apps.events.models import Event

# A subscribed calendar drops whatever the feed drops, so keep recent events
# in it for people looking back at what they went to.
CALENDAR_PAST_DAYS = 30


@require_safe
@cache_control(public=True, max_age=3600)
def events_calendar(request):
    """Every upcoming event, for calendar apps to check regularly."""
    from apps.pages.models import SiteBranding

    events = Event.objects.filter(
        is_published=True,
        start_datetime__gte=timezone.now() - timedelta(days=CALENDAR_PAST_DAYS),
    ).select_related("venue")
    site_name = SiteBranding.load(request_or_site=request).site_name or settings.WAGTAIL_SITE_NAME
    return HttpResponse(
        calendar_text(events, site_url(""), name=f"{site_name} events"),
        content_type="text/calendar; charset=utf-8",
    )


class UpcomingEventsFeed(Feed):
    title = "Upcoming Events — Oil Region Creative Hub"
    description = "Concerts, art shows, maker markets, and more."
    link = "/events/"

    def __init__(self):
        super().__init__()
        site_name = getattr(settings, "WAGTAIL_SITE_NAME", "Oil Region Creative Hub")
        self.title = f"Upcoming Events — {site_name}"

    def items(self):
        return Event.objects.filter(
            is_published=True,
            start_datetime__gte=timezone.now(),
        ).select_related("venue").order_by("start_datetime")[:20]

    def item_title(self, item):
        return item.title

    def item_description(self, item):
        parts = [item.get_event_type_display()]
        if item.venue:
            parts.append(f"at {item.venue.name}, {item.venue.city}")
        parts.append(timezone.localtime(item.start_datetime).strftime("%A, %B %d at %I:%M %p"))
        if item.is_free:
            parts.append("Free")
        elif item.ticket_price_cents:
            parts.append(item.ticket_price_display)
        return " — ".join(parts)

    def item_link(self, item):
        return item.get_absolute_url()

    def item_pubdate(self, item):
        return item.created_at


class BlogFeed(Feed):
    title = "Blog — Oil Region Creative Hub"
    description = "News, creator spotlights, and updates."
    link = "/blog/"

    def __init__(self):
        super().__init__()
        site_name = getattr(settings, "WAGTAIL_SITE_NAME", "Oil Region Creative Hub")
        self.title = f"Blog — {site_name}"

    def items(self):
        from apps.pages.models import BlogPost
        return BlogPost.objects.live().order_by("-first_published_at")[:20]

    def item_title(self, item):
        return item.title

    def item_description(self, item):
        return item.subtitle or item.search_description or ""

    def item_link(self, item):
        return item.url

    def item_pubdate(self, item):
        return item.first_published_at
