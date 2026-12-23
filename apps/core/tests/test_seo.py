"""
The structured-data template tag + per-object OpenGraph. Each app tests the
data it builds in its own test_seo.py.
"""
import json

from django.template import Context, Template
from django.test import TestCase
from django.urls import reverse

from apps.events.tests.helpers import make_event
from apps.venues.tests.helpers import make_venue


class StructuredDataScriptTagTest(TestCase):
    def _render(self, obj):
        t = Template("{% load seo %}{% structured_data_script obj %}")
        return t.render(Context({"obj": obj}))

    def test_renders_ld_json_script(self):
        out = self._render(make_venue(name="Scripted Venue"))
        self.assertIn('<script type="application/ld+json">', out)
        self.assertIn('"@type": "MusicVenue"', out)

    def test_renders_nothing_for_objects_without_structured_data(self):
        self.assertEqual(self._render(object()), "")
        self.assertEqual(self._render(None), "")

    def test_escapes_angle_brackets_to_prevent_script_breakout(self):
        """A venue named with </script> must not break out of the JSON-LD
        block — <, >, & are escaped to unicode."""
        venue = make_venue(name="</script><script>alert(1)</script>")
        out = self._render(venue)
        self.assertNotIn("</script><script>", out)
        self.assertIn("\\u003c", out)  # the < was escaped
        # The JSON payload still parses and carries the raw name.
        payload = out.split(">", 1)[1].rsplit("<", 1)[0]
        decoded = json.loads(payload.replace("\\u003c", "<").replace("\\u003e", ">").replace("\\u0026", "&"))
        self.assertEqual(decoded["name"], "</script><script>alert(1)</script>")


class OpenGraphTest(TestCase):
    def test_venue_detail_sets_per_object_og_and_ld(self):
        venue = make_venue(name="OG Venue")
        r = self.client.get(reverse("venues:detail", kwargs={"slug": venue.slug}))
        self.assertContains(r, '<meta property="og:title" content="OG Venue">')
        self.assertContains(r, "application/ld+json")

    def test_event_detail_has_meta_description_now(self):
        event = make_event(title="Described Event")
        r = self.client.get(event.get_absolute_url())
        self.assertContains(r, '<meta name="description"')
        self.assertContains(r, "Described Event")
