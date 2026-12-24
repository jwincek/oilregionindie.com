"""Ampersands, apostrophes, and "<3" must read the same everywhere."""

import html
import re

from django.core import mail
from django.test import TestCase
from django.urls import reverse

from apps.core.rich_text import clean_html, editable, plain_text
from apps.creators.models import CreatorProfile
from apps.creators.tests.helpers import make_creator, make_user
from apps.events.tests.helpers import make_event
from apps.hub.digest import send_digest
from apps.venues.tests.helpers import make_venue


class HelpersTest(TestCase):
    def test_people_get_back_what_they_typed(self):
        for typed in ("Rock & Roll", "I <3 folk & R&B", "5 > 4", "a & b\n\nc",
                      '<a href="https://x.com/?a=1&b=2">x & y</a>', "&copy; 2026"):
            with self.subTest(typed):
                self.assertEqual(editable(clean_html(typed)), typed)

    def test_saving_again_never_changes_the_text(self):
        for typed in ("&lt;b&gt;", "&amp;lt;", "&lt;script&gt;", "&amp;copy;", "x &lt;y& z"):
            stored = clean_html(typed)
            with self.subTest(typed):
                self.assertEqual(clean_html(editable(stored)), stored)

    def test_bold_and_italic_are_kept(self):
        self.assertEqual(clean_html("<b>a</b> <i>b</i>"), "<b>a</b> <i>b</i>")

    def test_plain_text_keeps_words_and_lines_apart(self):
        self.assertEqual(
            plain_text("<h2>Hi</h2><p>One &amp; two<br>three</p><ul><li>a</li><li>b</li></ul>"),
            "Hi\nOne & two\nthree\n\na\nb",
        )


class AwkwardTextTest(TestCase):
    def test_edit_page_shows_what_was_typed(self):
        user = make_user()
        make_creator(user=user, bio="Rock &amp; Roll &lt;3")
        page = self.client
        page.force_login(user)
        source = page.get(reverse("creators:edit")).content.decode()
        box = re.search(r'<textarea name="bio".*?>(.*?)</textarea>', source, re.S)[1]
        self.assertEqual(html.unescape(box).strip(), "Rock & Roll <3")

    def test_calendar_file_is_plain_text(self):
        event = make_event(description="<p>Rock &amp; Roll</p><p>Doors at 7</p>")
        ics = self.client.get(reverse("events:ics", args=[event.slug])).content.decode()
        self.assertIn("DESCRIPTION:Rock & Roll\\n\\nDoors at 7\r\n", ics)

    def test_calendar_file_lines_cannot_be_split(self):
        event = make_event(title="A\rB", description="One\r\nTwo")
        ics = self.client.get(reverse("events:ics", args=[event.slug])).content.decode()
        self.assertNotIn("\r", ics.replace("\r\n", ""))

    def test_search_engine_data_is_plain_text(self):
        for item in (make_event(description="<p>R&amp;B</p><p>Soul</p>"),
                     make_creator(bio="<p>R&amp;B</p><p>Soul</p>"),
                     make_venue(description="<p>R&amp;B</p><p>Soul</p>")):
            with self.subTest(item):
                self.assertEqual(item.structured_data()["description"], "R&B Soul")

    def test_digest_email_is_plain_text(self):
        user = make_user(email="fan@example.com")
        venue = make_venue(name="Belize's")
        user.profile.followed_venues.add(venue)
        make_event(title="Rock & Roll", venue=venue)
        self.assertTrue(send_digest(user.profile))
        self.assertIn("Rock & Roll at Belize's", mail.outbox[0].body)

    def test_search_finds_text_with_an_ampersand(self):
        text = "Rhythm &amp; Blues"
        for item, pages in (
            (make_event(title="Zed", description=text), ("events:listing", "search")),
            (make_creator(display_name="Yan", bio=text), ("creators:directory", "search")),
            (make_venue(name="Xavier", description=text), ("venues:directory", "search")),
        ):
            for name in pages:
                with self.subTest(item=item, page=name):
                    r = self.client.get(reverse(name), {"q": "rhythm & blues"})
                    self.assertContains(r, item.get_absolute_url())

    def test_saving_the_edit_form_keeps_the_bio(self):
        creator = make_creator(bio=clean_html("I <3 R&B"))
        shown = editable(creator.bio)
        CreatorProfile.objects.filter(pk=creator.pk).update(bio=clean_html(shown))
        creator.refresh_from_db()
        self.assertEqual(creator.bio, "I &lt;3 R&amp;B")
