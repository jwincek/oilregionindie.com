"""
schema.org structured data for creators.
"""

from django.test import TestCase

from apps.core.models import SocialPlatform
from apps.creators.models import CreatorSocialLink
from apps.creators.seo import creator_ld

from .helpers import make_creator, make_user


class CreatorStructuredDataTest(TestCase):
    def test_individual_is_person_group_is_musicgroup(self):
        self.assertEqual(
            creator_ld(make_creator(user=make_user(), profile_type="individual"))["@type"],
            "Person",
        )
        self.assertEqual(
            creator_ld(make_creator(user=make_user(), profile_type="band"))["@type"],
            "MusicGroup",
        )

    def test_google_business_link_flows_into_same_as(self):
        creator = make_creator(user=make_user())
        CreatorSocialLink.objects.create(
            creator=creator, platform=SocialPlatform.GOOGLE_BUSINESS,
            url="https://g.page/creator",
        )
        self.assertIn("https://g.page/creator", creator_ld(creator)["sameAs"])
