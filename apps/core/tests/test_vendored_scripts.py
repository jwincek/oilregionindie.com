"""A script from someone else's site can do anything on ours, so we host them."""

import re
from pathlib import Path

from django.contrib.staticfiles import finders
from django.test import TestCase


class PageScriptsTest(TestCase):
    def test_pages_load_scripts_from_our_own_files(self):
        html = self.client.get("/creators/").content.decode()
        sources = re.findall(r'<script[^>]*\bsrc="([^"]+)"', html)
        outside = {src for src in sources if not src.startswith("/static/")}
        self.assertEqual(outside, set())
        for name in ("htmx", "alpine"):
            self.assertTrue(any(name in src for src in sources), name)
        for src in sources:
            self.assertIsNotNone(finders.find(src.removeprefix("/static/")), src)

    def test_pages_use_the_built_stylesheet(self):
        self.assertContains(self.client.get("/creators/"), "/static/css/site.css")
        css = Path(finders.find("css/site.css")).read_text()
        # "prose" styles text people have written; without "form-input" and the
        # rest, form fields have no visible edges.
        for rule in (".prose ", ".form-input", ".form-select", ".form-textarea", ".bg-brand-50", ".text-ink-800", ".hover\\:underline:hover"):
            self.assertIn(rule, css)
