"""
Embed rendering pipeline for MediaItem.

Uses Wagtail's embeds module to fetch oEmbed HTML from providers like
YouTube, Vimeo, SoundCloud, and Bandcamp. The HTML is cached in
MediaItem.embed_html to avoid API calls on each page load.

Usage:
    from apps.creators.embeds import refresh_embed

    # On a single item:
    refresh_embed(media_item)

    # Called automatically on save via signal (see signals.py)
"""

import logging
import re
from html.parser import HTMLParser
from urllib.parse import urlsplit

from django.utils.html import format_html
from wagtail.embeds import embeds as wagtail_embeds
from wagtail.embeds.exceptions import EmbedException

logger = logging.getLogger(__name__)

# Providers that return audio players (need different aspect ratio)
AUDIO_PROVIDERS = {"soundcloud", "bandcamp", "spotify"}

# Sites whose players may appear on our pages, by the exact host their
# <iframe> loads from. Anything else is shown as a link. Audio players keep
# their own height; video players fill a 16:9 box.
EMBED_HOSTS = {
    "www.youtube.com": "video",
    "youtube.com": "video",
    "www.youtube-nocookie.com": "video",
    "player.vimeo.com": "video",
    "archive.org": "video",
    "w.soundcloud.com": "audio",
    "bandcamp.com": "audio",
    "open.spotify.com": "audio",
    "embed.music.apple.com": "audio",
    "www.mixcloud.com": "audio",
    "player-widget.mixcloud.com": "audio",
}
EMBED_SITE_NAMES = (
    "YouTube, Vimeo, SoundCloud, Bandcamp, Spotify, Apple Music, Mixcloud, "
    "or the Internet Archive"
)


def fetch_embed(url):
    """
    Fetch oEmbed data for a URL via Wagtail's embeds system.
    Returns a dict with html, thumbnail_url, title, provider_name,
    or None if the URL isn't embeddable.
    """
    try:
        embed = wagtail_embeds.get_embed(url, max_width=800)
        return {
            "html": embed.html,
            "thumbnail_url": embed.thumbnail_url or "",
            "title": embed.title or "",
            "provider_name": (embed.provider_name or "").lower(),
            "type": embed.type or "",
        }
    except EmbedException as e:
        logger.warning("Failed to fetch embed for %s: %s", url, e)
        return None
    except Exception as e:
        logger.error("Unexpected error fetching embed for %s: %s", url, e)
        return None


def refresh_embed(media_item):
    """
    Fetch oEmbed HTML for a MediaItem and save it to embed_html.
    Also auto-detects the media_type if it's set to 'embed'.
    Returns True if the embed was fetched successfully.
    """
    if not media_item.embed_url:
        return False

    data = fetch_embed(media_item.embed_url)
    if data is None:
        return False

    media_item.embed_html = clean_embed(data["html"])

    # Auto-detect media type from provider if not explicitly set
    # or if the generic "embed" type was selected
    if media_item.media_type == "embed" or not media_item.media_type:
        provider = data["provider_name"]
        if provider in AUDIO_PROVIDERS:
            media_item.media_type = "audio"
        elif data["type"] == "video" or provider in {"youtube", "vimeo"}:
            media_item.media_type = "video"
        else:
            media_item.media_type = "embed"

    # Save without triggering the signal again
    media_item.save(update_fields=["embed_html", "media_type"])
    return True


class _IframeFinder(HTMLParser):
    """Collects the attributes of the first <iframe> that has a src."""

    attrs = None

    def handle_starttag(self, tag, attrs):
        if tag == "iframe" and self.attrs is None and dict(attrs).get("src"):
            self.attrs = dict(attrs)


def _find_iframe(html):
    finder = _IframeFinder()
    finder.feed(html or "")
    finder.close()
    return finder.attrs or {}


def _approved_src(src):
    """Return (https address, kind) if src is a player we allow, else None."""
    src = (src or "").strip()
    if src.startswith("//"):
        src = f"https:{src}"
    # Browsers read a backslash as a slash and drop control characters, so
    # an address containing them may not lead where Python thinks it does.
    if "\\" in src or re.search(r"[\x00-\x20\x7f]", src):
        return None
    try:
        parts = urlsplit(src)
    except ValueError:
        return None
    # Comparing the whole netloc also refuses user names and ports.
    kind = EMBED_HOSTS.get(parts.netloc.lower())
    if parts.scheme not in ("http", "https") or kind is None:
        return None
    return parts._replace(scheme="https").geturl(), kind


def _audio_height(attrs):
    """The player's own height, from its attribute or its inline style."""
    match = (
        re.fullmatch(r"\s*(\d{1,4})(?:px)?\s*", attrs.get("height") or "")
        or re.search(r"(?:^|[;\s])height:\s*(\d{1,4})px", attrs.get("style") or "")
    )
    return min(max(int(match[1]), 60), 800) if match else 166


def clean_embed(html):
    """
    Rebuild embed code as a single plain <iframe> from an approved site.
    Returns "" if there isn't one.

    Nothing in the original is passed through as markup: only the address and
    the height are read from it. Creators paste this code and other sites'
    servers send it, so neither can be trusted to run on our pages.
    """
    attrs = _find_iframe(html)
    approved = _approved_src(attrs.get("src"))
    if not approved:
        return ""
    src, kind = approved
    return format_html(
        '<iframe src="{}" title="{}" width="100%" height="{}" style="border:0" '
        'loading="lazy" allow="autoplay; encrypted-media; fullscreen; picture-in-picture" '
        'referrerpolicy="strict-origin-when-cross-origin" allowfullscreen></iframe>',
        src,
        attrs.get("title") or "Media player",
        _audio_height(attrs) if kind == "audio" else "100%",
    )


def _link(url):
    if not re.match(r"https?://", url or "", re.IGNORECASE):
        return ""
    return format_html(
        '<a href="{}" target="_blank" rel="noopener nofollow" '
        'class="text-brand-600 hover:underline text-sm">{}</a>',
        url, url,
    )


def render_media_embed(html, url=""):
    """
    The player for a media item, or a plain link when its site isn't approved.

    This cleans again on the way out, so rows saved before clean_embed()
    existed, or edited in the admin, are safe too.
    """
    player = clean_embed(html)
    if not player:
        return _link(url or _find_iframe(html).get("src"))
    _, kind = _approved_src(_find_iframe(player)["src"])
    if kind == "audio":
        return format_html('<div class="embed-audio w-full">{}</div>', player)
    return format_html(
        '<div class="embed-video relative w-full" style="padding-bottom:56.25%">'
        '<div class="absolute inset-0">{}</div></div>', player,
    )
