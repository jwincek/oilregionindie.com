"""
schema.org structured data (JSON-LD) for creators.
"""

from apps.core.rich_text import plain_text
from apps.core.seo import image_url, same_as
from apps.core.site_url import site_url


def creator_ld(creator):
    data = {
        "@context": "https://schema.org",
        "@type": "MusicGroup" if creator.is_group else "Person",
        "name": creator.display_name,
        "url": site_url(creator.get_absolute_url()),
    }
    if creator.profile_image:
        data["image"] = image_url(creator.profile_image)
    if creator.bio:
        data["description"] = " ".join(plain_text(creator.bio).split())[:300]
    genres = [g.name for g in creator.genres.all()]
    if genres:
        data["genre"] = genres
    same = same_as(creator)
    if same:
        data["sameAs"] = same
    return data
