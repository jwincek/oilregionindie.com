"""Bios and descriptions keep the line breaks people type."""

from django.test import SimpleTestCase, TestCase

from apps.core.templatetags.user_text import user_html
from apps.creators.forms import CreatorProfileForm
from apps.creators.tests.helpers import make_creator
from apps.events.tests.helpers import make_event


class UserHtmlTest(SimpleTestCase):
    def test_plain_text_becomes_paragraphs(self):
        self.assertHTMLEqual(
            user_html("One\r\ntwo\r\n\r\n\r\nThree"), "<p>One<br>two</p><p>Three</p>",
        )

    def test_inline_tags_and_entities_are_kept(self):
        self.assertEqual(
            user_html("<strong>Rock</strong> &amp; &lt;roll&gt;"),
            "<p><strong>Rock</strong> &amp; &lt;roll&gt;</p>",
        )

    def test_own_paragraphs_are_left_alone(self):
        for html in ("<p>One</p>\n\n<p>Two</p>", "One<br>\nTwo", "<P>One</P>"):
            with self.subTest(html):
                self.assertEqual(user_html(html), html)

    def test_lists_and_headings_are_not_put_inside_paragraphs(self):
        self.assertHTMLEqual(
            user_html("Intro\n\n<ul>\n<li>A</li>\n</ul>\n\nOutro"),
            "<p>Intro</p><ul><li>A</li></ul><p>Outro</p>",
        )

    def test_nothing_gives_nothing(self):
        for value in ("", None, " \n "):
            self.assertEqual(user_html(value), "")


class PagesKeepLineBreaksTest(TestCase):
    TEXT = "First line\r\nSecond line\r\n\r\nNew paragraph"

    def test_creator_and_event_pages(self):
        for item in (make_creator(bio=self.TEXT), make_event(description=self.TEXT)):
            with self.subTest(item):
                r = self.client.get(item.get_absolute_url())
                self.assertContains(r, "<p>First line<br>Second line</p>")
                self.assertContains(r, "<p>New paragraph</p>")

    def test_forms_still_clean_the_text_first(self):
        form = CreatorProfileForm(data={"bio": "Hi\n\n<script>alert(1)</script><img src=x onerror=y>"})
        form.is_valid()
        html = user_html(form.cleaned_data["bio"])
        self.assertNotIn("<script", html)
        self.assertNotIn("<img", html)
