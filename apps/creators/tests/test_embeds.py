"""Media embeds: only plain players from approved sites reach a page."""
from unittest import mock

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import SimpleTestCase, TestCase
from django.urls import reverse

from apps.creators.embeds import clean_embed, refresh_embed, render_media_embed
from apps.creators.forms import MediaItemForm

from .helpers import make_creator, make_media_item, make_user

YOUTUBE = "https://www.youtube.com/embed/abc?feature=oembed&x=1"


class CleanEmbedTest(SimpleTestCase):
    def test_keeps_only_the_player(self):
        html = clean_embed(
            f'<script>bad()</script><iframe src="{YOUTUBE}" onload="bad()" '
            f'srcdoc="<b>bad</b>" title="A &quot;song&quot;"></iframe><img src=x onerror=bad()>'
        )
        self.assertIn('src="https://www.youtube.com/embed/abc?feature=oembed&amp;x=1"', html)
        self.assertIn('title="A &quot;song&quot;"', html)
        self.assertNotIn("bad", html)
        self.assertEqual(html.count("<"), 2)

    def test_cleaning_twice_changes_nothing(self):
        once = clean_embed(f'<iframe src="{YOUTUBE}"></iframe>')
        self.assertEqual(clean_embed(once), once)

    def test_audio_players_keep_their_height(self):
        src = "https://bandcamp.com/EmbeddedPlayer/track=1"
        for attrs, height in (
            ('style="border: 0; width: 100%; height: 120px;"', "120"),
            ('height="152"', "152"),
            ('style="line-height: 300px"', "166"),
            ("", "166"),
        ):
            with self.subTest(attrs):
                self.assertIn(f'height="{height}"', clean_embed(f'<iframe {attrs} src="{src}"></iframe>'))

    def test_protocol_relative_and_http_become_https(self):
        for prefix in ("//", "http://"):
            html = clean_embed(f'<iframe src="{prefix}player.vimeo.com/video/1"></iframe>')
            self.assertIn('src="https://player.vimeo.com/video/1"', html)

    def test_refuses_everything_else(self):
        for src in (
            "https://example.com/x",
            "https://www.youtube.com.example.com/x",
            "https://example.com/www.youtube.com",
            "https://www.youtube.com@example.com/x",
            "https://example.com\\@www.youtube.com/x",
            "https://www.youtube.com:8443/x",
            "https://[broken/x",
            "javascript:bad()//www.youtube.com",
            "data:text/html,bad",
            "/local",
            "",
        ):
            with self.subTest(src):
                self.assertEqual(clean_embed(f'<iframe src="{src}"></iframe>'), "")
        self.assertEqual(clean_embed(f'<embed src="{YOUTUBE}">'), "")


class RenderEmbedTest(SimpleTestCase):
    def test_stored_code_is_cleaned_when_shown(self):
        html = render_media_embed(f'<iframe src="{YOUTUBE}"></iframe><script>bad()</script>')
        self.assertIn("embed-video", html)
        self.assertNotIn("script", html)

    def test_other_sites_become_a_link(self):
        html = render_media_embed('<iframe src="https://example.com/p"></iframe>')
        self.assertIn('<a href="https://example.com/p"', html)
        self.assertNotIn("<iframe", html)

    def test_link_is_escaped(self):
        html = render_media_embed("", 'https://example.com/"><b>')
        self.assertNotIn("<b>", html)

    def test_only_web_links(self):
        self.assertEqual(render_media_embed('<iframe src="javascript:bad()"></iframe>'), "")


class SaveEmbedTest(TestCase):
    def form(self, files=None, **data):
        return MediaItemForm(files=files, data={
            "title": "T", "media_type": "audio", "sort_order": 0, **data,
        })

    def test_form_stores_clean_code(self):
        form = self.form(embed_code=f'<iframe src="{YOUTUBE}"></iframe><script>bad()</script>')
        self.assertTrue(form.is_valid(), form.errors)
        self.assertNotIn("script", form.cleaned_data["embed_code"])

    def test_form_explains_other_sites(self):
        form = self.form(embed_code='<iframe src="https://example.com/p"></iframe>')
        self.assertIn("Bandcamp", form.errors["embed_code"][0])

    def test_form_refuses_files_that_run_as_pages(self):
        for name, ok in (("a.html", False), ("a.svg", False), ("a.png.htm", False), ("a.MP3", True)):
            with self.subTest(name):
                form = self.form(files={"file": SimpleUploadedFile(name, b"x")})
                self.assertEqual("file" not in form.errors, ok)

    def test_fetched_code_is_cleaned(self):
        with mock.patch("apps.creators.embeds.fetch_embed", return_value={
            "html": f'<iframe src="{YOUTUBE}"></iframe><script>bad()</script>',
            "provider_name": "youtube", "type": "video",
        }):
            item = make_media_item(make_creator(), embed_url="https://youtu.be/abc")
            refresh_embed(item)
        item.refresh_from_db()
        self.assertIn("<iframe", item.embed_html)
        self.assertNotIn("script", item.embed_html)


class PreviewTest(TestCase):
    def setUp(self):
        self.creator = make_creator()
        self.client.force_login(self.creator.user)

    def preview(self, url, html=None):
        data = html and {"html": html, "title": "<b>Song</b>"}
        with mock.patch("apps.creators.views.fetch_embed", return_value=data) as fetch:
            r = self.client.get(reverse("creators:preview_embed"), {"embed_url": url})
        return r, fetch

    def test_shows_a_clean_player(self):
        r, _ = self.preview(
            "https://youtu.be/abc", f'<iframe src="{YOUTUBE}"></iframe><script>bad()</script>',
        )
        self.assertContains(r, "https://www.youtube.com/embed/abc")
        self.assertContains(r, "&lt;b&gt;Song")
        self.assertNotContains(r, "script")

    def test_says_when_it_will_be_a_link(self):
        for html in (None, '<iframe src="https://example.com/p"></iframe>'):
            r, _ = self.preview("https://example.com/song", html)
            self.assertContains(r, "show it as a link")
            self.assertContains(r, 'href="https://example.com/song"')

    def test_bad_address_is_not_fetched(self):
        for url in ("", "song", "javascript:bad()"):
            r, fetch = self.preview(url)
            self.assertContains(r, "full web address")
            fetch.assert_not_called()

    def test_needs_a_creator_profile(self):
        self.client.force_login(make_user())
        self.assertEqual(self.preview("https://youtu.be/abc")[0].status_code, 404)

    def test_form_no_longer_asks_another_site(self):
        r = self.client.get(reverse("creators:add_media"), HTTP_HX_REQUEST="true")
        self.assertContains(r, reverse("creators:preview_embed", args=[self.creator.slug]))
        self.assertNotContains(r, "noembed")
