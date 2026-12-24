"""
Accessibility rules that are easy to break without noticing. These read the
templates and themes; they don't replace trying a page with a keyboard.
"""

import re
from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase, TestCase

ROOT = Path(settings.BASE_DIR)
TEMPLATES = [*ROOT.glob("templates/**/*.html"), *ROOT.glob("themes/*/templates/**/*.html")]


def palette(css):
    return {
        name: tuple(int(n) for n in rgb.split())
        for name, rgb in re.findall(r"--color-([a-z]+-\d+):\s*(\d+ \d+ \d+)", css)
    }


def contrast(a, b):
    """The WCAG contrast ratio of two colours, from 1 to 21."""
    def luminance(rgb):
        r, g, b = (
            c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4
            for c in (v / 255 for v in rgb)
        )
        return 0.2126 * r + 0.7152 * g + 0.0722 * b

    dark, light = sorted((luminance(a), luminance(b)))
    return (light + 0.05) / (dark + 0.05)


class ThemeContrastTest(SimpleTestCase):
    def test_text_is_readable_in_every_theme(self):
        base = palette((ROOT / "templates/base.html").read_text())
        for css in ROOT.glob("themes/*/theme.css"):
            colours = {"white": (255, 255, 255), **base, **palette(css.read_text())}
            pairs = [
                *((text, bg) for text in ("ink-500", "ink-600", "brand-600", "brand-700")
                  for bg in ("white", "brand-50", "ink-50")),
                ("ink-600", "ink-100"), ("brand-700", "brand-100"),
                ("ink-300", "ink-800"), ("ink-300", "ink-900"), ("brand-300", "ink-800"),
            ]
            for text, bg in pairs:
                with self.subTest(theme=css.parent.name, text=text, background=bg):
                    self.assertGreaterEqual(contrast(colours[text], colours[bg]), 4.5)


class TemplateTest(SimpleTestCase):
    def assertNowhere(self, pattern, why):
        found = [
            f"{path.relative_to(ROOT)}: {match[0][:80]}"
            for path in TEMPLATES
            for match in re.finditer(pattern, path.read_text(), re.S)
        ]
        self.assertEqual(found, [], why)

    def test_no_text_too_faint_to_read(self):
        self.assertNowhere(
            r"(?<![\w:-])text-(ink-400|(red|green|amber|yellow)-[1-5]00|(green|amber|yellow)-600)\b(?=[^>]*>\s*[\w{])",
            "Use ink-500 or darker, or shade 700 of a status colour",
        )

    def test_controls_do_not_wait_for_a_mouse(self):
        self.assertNowhere(
            r"opacity-0[^\"]*group-hover:opacity", "Touch and keyboard users never hover"
        )

    def test_labels_belong_to_a_field(self):
        """A label needs for="", or the field inside it."""
        self.assertNowhere(
            r"<label(?![^>]*\sfor=)[^>]*>(?:(?!</label>|<input|<select|<textarea|\{\{ *[\w.]*(?:\.tag|form\.\w+) *\}\}).)*</label>",
            "Add for= to the label; name a set of choices with role=group",
        )


class PageTest(TestCase):
    def test_keyboard_users_can_skip_the_menu(self):
        html = self.client.get("/events/").content.decode()
        self.assertLess(html.index('href="#main"'), html.index("<nav"))
        self.assertIn('<main id="main"', html)
