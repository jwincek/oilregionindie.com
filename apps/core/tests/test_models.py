"""
Tests for core app models and signals.

Covers: Address properties, UserProfile auto-creation, display_name fallback.
"""

from django.contrib.auth import get_user_model
from django.test import TestCase

from apps.core.models import Address, UserProfile

User = get_user_model()


# ---------------------------------------------------------------------------
# Address
# ---------------------------------------------------------------------------


class AddressModelTest(TestCase):
    def test_short_display(self):
        addr = Address.objects.create(city="Oil City", state="PA")
        self.assertEqual(addr.short_display, "Oil City, PA")

    def test_short_display_city_only(self):
        addr = Address.objects.create(city="Franklin", state="")
        self.assertEqual(addr.short_display, "Franklin")

    def test_full_display(self):
        addr = Address.objects.create(
            street="123 Seneca St", city="Oil City", state="PA", zip_code="16301"
        )
        self.assertEqual(addr.full_display, "123 Seneca St, Oil City, PA, 16301")

    def test_full_display_without_street(self):
        addr = Address.objects.create(city="Titusville", state="PA", zip_code="16354")
        self.assertEqual(addr.full_display, "Titusville, PA, 16354")

    def test_full_display_with_street_2(self):
        addr = Address.objects.create(
            street="100 Main St", street_2="Suite 3", city="Franklin", state="PA"
        )
        self.assertEqual(addr.full_display, "100 Main St, Suite 3, Franklin, PA")

    def test_str_uses_short_display(self):
        addr = Address.objects.create(city="Oil City", state="PA")
        self.assertEqual(str(addr), "Oil City, PA")

    def test_has_coordinates_true(self):
        addr = Address.objects.create(
            city="Oil City", state="PA",
            latitude=41.4340, longitude=-79.7026,
        )
        self.assertTrue(addr.has_coordinates)

    def test_has_coordinates_false(self):
        addr = Address.objects.create(city="Oil City", state="PA")
        self.assertFalse(addr.has_coordinates)

    def test_has_coordinates_partial(self):
        addr = Address.objects.create(city="Oil City", state="PA", latitude=41.4340)
        self.assertFalse(addr.has_coordinates)

    def test_default_country(self):
        addr = Address.objects.create(city="Oil City", state="PA")
        self.assertEqual(addr.country, "US")

    # -----------------------------------------------------------------
    # Stale-coordinate prevention: editing the place text must clear
    # coordinates that describe the old place, or the address silently
    # points at the wrong location forever (geocode_all_pending only
    # re-geocodes rows where latitude IS NULL).
    # -----------------------------------------------------------------

    def test_creating_with_coordinates_keeps_them(self):
        addr = Address.objects.create(
            street="210 Seneca St", city="Oil City", state="PA",
            latitude=41.4352, longitude=-79.7089,
        )
        self.assertTrue(addr.has_coordinates)

    def test_editing_street_clears_coordinates(self):
        addr = Address.objects.create(
            street="210 Seneca St", city="Oil City", state="PA",
            latitude=41.4352, longitude=-79.7089,
        )
        addr.street = "500 Washington Ave"
        addr.save()
        addr.refresh_from_db()
        self.assertFalse(addr.has_coordinates)

    def test_editing_city_clears_coordinates(self):
        addr = Address.objects.create(
            city="Oil City", state="PA", latitude=41.4352, longitude=-79.7089,
        )
        addr.city = "Franklin"
        addr.save()
        addr.refresh_from_db()
        self.assertFalse(addr.has_coordinates)

    def test_resave_without_text_change_keeps_coordinates(self):
        """geocode_address() itself calls save(update_fields=[...]) right
        after setting coordinates — that must not immediately wipe out
        what it just set."""
        addr = Address.objects.create(street="210 Seneca St", city="Oil City", state="PA")
        addr.latitude = 41.4352
        addr.longitude = -79.7089
        addr.save(update_fields=["latitude", "longitude"])
        addr.refresh_from_db()
        self.assertTrue(addr.has_coordinates)

    def test_restricted_update_fields_still_persists_the_clear(self):
        """A caller that saves with update_fields limited to the text
        columns must not accidentally keep stale coordinates in the DB
        just because "latitude" wasn't in its update_fields list."""
        addr = Address.objects.create(
            street="210 Seneca St", city="Oil City", state="PA",
            latitude=41.4352, longitude=-79.7089,
        )
        addr.street = "500 Washington Ave"
        addr.save(update_fields=["street"])
        addr.refresh_from_db()
        self.assertFalse(addr.has_coordinates)

    def test_text_change_with_new_coordinates_in_same_save_is_preserved(self):
        """If a caller corrects the text and supplies freshly-verified
        coordinates in the same save, that deliberate correction must
        not be undone."""
        addr = Address.objects.create(
            street="210 Seneca St", city="Oil City", state="PA",
            latitude=41.4340, longitude=-79.7025,
        )
        addr.street = "500 Washington Ave"
        addr.latitude = 41.4360
        addr.longitude = -79.7090
        addr.save()
        addr.refresh_from_db()
        self.assertEqual(float(addr.latitude), 41.4360)
        self.assertEqual(float(addr.longitude), -79.7090)

    def test_directions_url_prefers_coordinates(self):
        """The directions link must point at the stored pin, not the
        address text — otherwise Google re-geocodes and can miss."""
        addr = Address.objects.create(
            street="210 Seneca St", city="Oil City", state="PA",
            latitude=41.4347, longitude=-79.7088,
        )
        addr.refresh_from_db()  # reflect the stored 6-place Decimal, as in production
        url = addr.directions_url
        self.assertIn("41.434700,-79.708800", url)
        self.assertNotIn("Seneca", url)  # text not used when coords exist

    def test_directions_url_falls_back_to_text_without_coordinates(self):
        addr = Address.objects.create(street="210 Seneca St", city="Oil City", state="PA")
        url = addr.directions_url
        self.assertIn("Seneca", url)
        self.assertIn("google.com/maps", url)

    def test_directions_url_empty_when_no_coords_and_no_text(self):
        addr = Address.objects.create()  # all blank
        self.assertEqual(addr.directions_url, "")

    def test_manual_coordinates_survive_a_text_edit(self):
        """A hand-placed pin (coordinates_manual) must NOT be cleared when
        the address text is later edited — the human's correction is
        deliberate and sticky, unlike auto-geocoded coordinates."""
        addr = Address.objects.create(
            street="210 Seneca St", city="Oil City", state="PA",
            latitude=41.4340, longitude=-79.7090, coordinates_manual=True,
        )
        addr.street = "212 Seneca St"
        addr.save()
        addr.refresh_from_db()
        self.assertTrue(addr.has_coordinates)
        self.assertEqual(float(addr.latitude), 41.4340)


# ---------------------------------------------------------------------------
# UserProfile auto-creation signal
# ---------------------------------------------------------------------------


class UserProfileSignalTest(TestCase):
    def test_profile_auto_created_on_user_creation(self):
        user = User.objects.create_user(
            username="signaltest", email="signal@example.com", password="test123"
        )
        self.assertTrue(hasattr(user, "profile"))
        self.assertIsInstance(user.profile, UserProfile)

    def test_profile_not_duplicated_on_user_save(self):
        user = User.objects.create_user(
            username="savetest", email="save@example.com", password="test123"
        )
        user.first_name = "Updated"
        user.save()
        self.assertEqual(UserProfile.objects.filter(user=user).count(), 1)


# ---------------------------------------------------------------------------
# UserProfile
# ---------------------------------------------------------------------------


class UserProfileModelTest(TestCase):
    def test_display_name_when_set(self):
        user = User.objects.create_user(
            username="named", email="named@example.com", password="test123"
        )
        user.profile.display_name = "Jerome"
        user.profile.save()
        self.assertEqual(user.profile.get_display_name(), "Jerome")
        self.assertEqual(str(user.profile), "Jerome")

    def test_display_name_falls_back_to_username_not_email(self):
        user = User.objects.create_user(
            username="fallback", email="private.person@example.com", password="test123"
        )
        self.assertEqual(user.profile.get_display_name(), "fallback")

    def test_display_name_hides_an_email_used_as_username(self):
        user = User.objects.create_user(
            username="someone@example.com", email="someone@example.com", password="test123"
        )
        self.assertEqual(user.profile.get_display_name(), "someone")

    def test_defaults(self):
        user = User.objects.create_user(
            username="defaults", email="defaults@example.com", password="test123"
        )
        profile = user.profile
        self.assertEqual(profile.display_name, "")
        self.assertEqual(profile.bio, "")
        self.assertEqual(profile.location, "")
        self.assertTrue(profile.email_digest)
        self.assertIsNone(profile.address)
        self.assertEqual(profile.followed_creators.count(), 0)
        self.assertEqual(profile.followed_venues.count(), 0)

    def test_follow_creators(self):
        from apps.creators.tests.helpers import make_creator
        user = User.objects.create_user(
            username="fan", email="fan@example.com", password="test123"
        )
        creator = make_creator(display_name="Followed Artist")
        user.profile.followed_creators.add(creator)
        self.assertEqual(user.profile.followed_creators.count(), 1)
        self.assertIn(user.profile, creator.followers.all())

    def test_follow_venues(self):
        from apps.venues.tests.helpers import make_venue
        user = User.objects.create_user(
            username="venufan", email="venufan@example.com", password="test123"
        )
        venue = make_venue(name="Followed Venue")
        user.profile.followed_venues.add(venue)
        self.assertEqual(user.profile.followed_venues.count(), 1)
        self.assertIn(user.profile, venue.followers.all())


# ---------------------------------------------------------------------------
# AvailabilityType
# ---------------------------------------------------------------------------


class AvailabilityTypeTest(TestCase):
    def test_auto_slug(self):
        from apps.core.models import AvailabilityType
        at = AvailabilityType(name="Available for Booking", applies_to="creator")
        at.save()
        self.assertEqual(at.slug, "available-for-booking")

    def test_preserves_explicit_slug(self):
        from apps.core.models import AvailabilityType
        at = AvailabilityType(name="Test", slug="custom", applies_to="creator")
        at.save()
        self.assertEqual(at.slug, "custom")

    def test_str(self):
        from apps.core.models import AvailabilityType
        at = AvailabilityType.objects.create(name="Open to Collaboration", applies_to="creator")
        self.assertEqual(str(at), "Open to Collaboration")

    def test_for_creators(self):
        from apps.core.models import AvailabilityType
        AvailabilityType.objects.create(name="Creator Only", applies_to="creator")
        AvailabilityType.objects.create(name="Venue Only", applies_to="venue")
        AvailabilityType.objects.create(name="Both Type", applies_to="both")
        creator_types = AvailabilityType.for_creators()
        names = set(creator_types.values_list("name", flat=True))
        self.assertIn("Creator Only", names)
        self.assertIn("Both Type", names)
        self.assertNotIn("Venue Only", names)

    def test_for_venues(self):
        from apps.core.models import AvailabilityType
        AvailabilityType.objects.create(name="Creator Only V", applies_to="creator")
        AvailabilityType.objects.create(name="Venue Only V", applies_to="venue")
        AvailabilityType.objects.create(name="Both Type V", applies_to="both")
        venue_types = AvailabilityType.for_venues()
        names = set(venue_types.values_list("name", flat=True))
        self.assertIn("Venue Only V", names)
        self.assertIn("Both Type V", names)
        self.assertNotIn("Creator Only V", names)


# ---------------------------------------------------------------------------
# ProfileAvailability
# ---------------------------------------------------------------------------


class ProfileAvailabilityTest(TestCase):
    def setUp(self):
        from apps.core.models import AvailabilityType
        self.avail_booking = AvailabilityType.objects.create(
            name="Available for Booking", applies_to="creator", sort_order=1,
        )
        self.avail_commissions = AvailabilityType.objects.create(
            name="Accepting Commissions", applies_to="creator", sort_order=2,
        )

    def test_create_for_creator(self):
        from apps.core.models import ProfileAvailability
        from apps.creators.tests.helpers import make_creator
        creator = make_creator(display_name="Avail Test")
        pa = ProfileAvailability.objects.create(
            creator=creator, availability_type=self.avail_booking,
            note="Weekends only",
        )
        self.assertIn("Available for Booking", str(pa))
        self.assertIn("Active", str(pa))
        self.assertEqual(pa.profile, creator)

    def test_create_for_venue(self):
        from apps.core.models import AvailabilityType, ProfileAvailability
        from apps.venues.tests.helpers import make_venue
        avail_venue = AvailabilityType.objects.create(
            name="Accepting Requests", applies_to="venue",
        )
        venue = make_venue(name="Avail Venue")
        pa = ProfileAvailability.objects.create(
            venue=venue, availability_type=avail_venue,
        )
        self.assertEqual(pa.profile, venue)

    def test_paused_availability(self):
        from apps.core.models import ProfileAvailability
        from apps.creators.tests.helpers import make_creator
        creator = make_creator(display_name="Pause Test")
        pa = ProfileAvailability.objects.create(
            creator=creator, availability_type=self.avail_booking,
            is_active=False,
        )
        self.assertIn("Paused", str(pa))

    def test_active_availabilities_property(self):
        from apps.core.models import ProfileAvailability
        from apps.creators.tests.helpers import make_creator
        creator = make_creator(display_name="Active Test")
        ProfileAvailability.objects.create(
            creator=creator, availability_type=self.avail_booking, is_active=True,
        )
        ProfileAvailability.objects.create(
            creator=creator, availability_type=self.avail_commissions, is_active=False,
        )
        active = list(creator.active_availabilities)
        self.assertEqual(len(active), 1)
        self.assertEqual(active[0].availability_type.name, "Available for Booking")

    def test_is_available_for_booking(self):
        from apps.core.models import ProfileAvailability
        from apps.creators.tests.helpers import make_creator
        creator = make_creator(display_name="Booking Check")
        self.assertFalse(creator.is_available_for_booking)
        ProfileAvailability.objects.create(
            creator=creator, availability_type=self.avail_booking, is_active=True,
        )
        self.assertTrue(creator.is_available_for_booking)

    def test_unique_constraint_per_creator(self):
        from django.db import IntegrityError
        from apps.core.models import ProfileAvailability
        from apps.creators.tests.helpers import make_creator
        creator = make_creator(display_name="Unique Test")
        ProfileAvailability.objects.create(
            creator=creator, availability_type=self.avail_booking,
        )
        with self.assertRaises(IntegrityError):
            ProfileAvailability.objects.create(
                creator=creator, availability_type=self.avail_booking,
            )
