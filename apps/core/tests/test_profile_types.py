"""
Tests for apps.core.profile_types and the views that rely on it.
"""

from django.test import TestCase
from django.urls import reverse

from apps.core.models import ProfileAvailability, UserProfile
from apps.core.profile_types import all_profile_types, get_profile_type
from apps.creators.models import CreatorProfile
from apps.creators.tests.helpers import make_user
from apps.venues.models import VenueProfile
from apps.venues.tests.helpers import make_venue


class ProfileTypeRegistryTest(TestCase):
    def test_creators_and_venues_are_registered(self):
        self.assertIs(get_profile_type("creator").model, CreatorProfile)
        self.assertIs(get_profile_type("venue").model, VenueProfile)

    def test_unknown_type_is_none(self):
        self.assertIsNone(get_profile_type("band"))

    def test_registered_fields_point_at_the_registered_model(self):
        """A typo in follow_field or key would otherwise fail only when
        someone follows a profile or adds an availability flag."""
        for kind in all_profile_types():
            with self.subTest(kind=kind.key):
                follow = UserProfile._meta.get_field(kind.follow_field)
                self.assertIs(follow.related_model, kind.model)
                availability = ProfileAvailability._meta.get_field(kind.key)
                self.assertIs(availability.related_model, kind.model)

    def test_views_404_on_an_unknown_type(self):
        user = make_user()
        venue = make_venue(user=user)
        self.client.force_login(user)
        for name in ("availability_list", "request_removal"):
            with self.subTest(view=name):
                r = self.client.get(reverse(name, args=["band", venue.slug]))
                self.assertEqual(r.status_code, 404)
