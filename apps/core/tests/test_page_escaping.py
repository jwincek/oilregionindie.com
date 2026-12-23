"""Names and search text must stay text wherever a script reads them."""
import json
import re
from html import unescape

from django.template import Context, Template
from django.test import SimpleTestCase, TestCase
from django.urls import reverse

from apps.creators.tests.helpers import make_genre

MARKUP = "zq'\"></script><b>zq"


class SelectDataTest(SimpleTestCase):
    def render(self, template, **context):
        return Template("{% load filter_tags %}" + template).render(Context(context))

    def test_searchable_select(self):
        html = self.render(
            '{% searchable_options_json items "value" "label" as o %}'
            '{% searchable_select_data o current label as x %}<div x-data="{{ x }}">',
            items=[{"value": "a", "label": MARKUP}], current=MARKUP, label=MARKUP,
        )
        # One tag, one attribute; and each value reads back as it went in.
        self.assertRegex(html, r'^<div x-data="[^"<>]*">$')
        code = unescape(html)
        self.assertEqual(code.count(json.dumps(MARKUP)), 3)

    def test_multi_select_keeps_apostrophes(self):
        options = json.dumps([{"value": "1", "label": "Rock 'n' Roll"}])
        html = self.render(
            '{% multi_select_data o s as x %}<div x-data="{{ x }}">', o=options, s='["1"]',
        )
        self.assertIn(options, unescape(html))

    def test_initials(self):
        html = self.render('{% load initials %}{% initials_avatar "<b >c" %}')
        self.assertIn("&lt;&gt;</text>", html)


class DirectoryFilterTest(TestCase):
    def test_filter_values_are_escaped(self):
        make_genre(name="Rock 'n' Roll")
        for name in ("skill", "genre", "q"):
            with self.subTest(name):
                r = self.client.get(reverse("creators:directory"), {name: MARKUP})
                self.assertNotContains(r, "<b>zq")
