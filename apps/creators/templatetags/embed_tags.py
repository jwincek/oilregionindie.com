from django import template

from apps.creators.embeds import render_media_embed

register = template.Library()


@register.filter
def render_embed(media_item):
    """
    Render a MediaItem's player, or a link if its site isn't approved.

    Usage: {{ item|render_embed }}
    """
    return render_media_embed(media_item.embed_html, media_item.embed_url)
