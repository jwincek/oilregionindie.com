"""One place that turns a title or name into the slug used in its address."""

import uuid

from django.utils.text import slugify


def unique_slug(instance, text, siblings, *, fallback, reserved=()):
    """
    Return a slug for ``instance`` that no row in ``siblings`` already uses.

    ``fallback`` is used when nothing in ``text`` survives slugify ("★★★", or a
    title in a non-Latin script): a blank slug has no URL, so every page that
    links to the item would fail. ``reserved`` holds words that already mean
    something else at that level of the site's addresses, such as /events/past/.
    """
    max_length = instance._meta.get_field("slug").max_length
    base = slugify(text)[:max_length].strip("-_")
    if not base:
        base = f"{fallback}-{uuid.uuid4().hex[:8]}"

    siblings = siblings.exclude(pk=instance.pk)
    slug, counter = base, 0
    while slug in reserved or siblings.filter(slug=slug).exists():
        counter += 1
        suffix = f"-{counter}"
        slug = base[:max_length - len(suffix)] + suffix
    return slug
