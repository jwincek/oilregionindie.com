"""A script from someone else's site can do anything on ours, so we host them."""

import re

from django.contrib.staticfiles import finders
from django.test import TestCase

# Tailwind needs a build step before we can host it.
ALLOWED = {"https://cdn.tailwindcss.com"}


class PageScriptsTest(TestCase):
    def test_pages_load_scripts_from_our_own_files(self):
        html = self.client.get("/creators/").content.decode()
        sources = re.findall(r'<script[^>]*\bsrc="([^"]+)"', html)
        outside = {src for src in sources if not src.startswith("/static/")}
        self.assertEqual(outside, ALLOWED)
        for name in ("htmx", "alpine"):
            self.assertTrue(any(name in src for src in sources), name)
        for src in set(sources) - outside:
            self.assertIsNotNone(finders.find(src.removeprefix("/static/")), src)
