"""A venue's public contact details become links, so they are checked."""
from django.test import TestCase

from apps.venues.forms import VenueContactForm
from apps.venues.models import VenueContact

from .helpers import make_venue


class ContactLinkTest(TestCase):
    def errors(self, method, value):
        return VenueContactForm({
            "contact_type": "booking", "method": method, "value": value, "sort_order": 0,
        }).errors

    def test_value_must_match_its_method(self):
        for method, value, ok in (
            ("form", "https://example.com/contact", True),
            ("form", "javascript:bad()", False),
            ("form", "example.com", False),
            ("email", "book@example.com", True),
            ("email", "not an address", False),
            ("phone", "814-555-0100 ext. 2", True),
        ):
            with self.subTest(method=method, value=value):
                self.assertEqual("value" not in self.errors(method, value), ok)

    def test_older_bad_links_are_not_shown(self):
        venue = make_venue()
        VenueContact.objects.create(venue=venue, contact_type="booking", method="form", value="javascript:bad()")
        VenueContact.objects.create(venue=venue, contact_type="press", method="form", value="https://example.com/ok")
        r = self.client.get(venue.get_absolute_url())
        self.assertNotContains(r, "javascript:bad()")
        self.assertContains(r, 'href="https://example.com/ok"')
