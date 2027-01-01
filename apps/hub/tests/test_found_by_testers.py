"""Things people try in their first week: searching for a craft, pasting a link."""

from django.test import SimpleTestCase, TestCase
from django.urls import reverse
from wagtail.models import Site

from apps.community.models import CommunityPost
from apps.core.templatetags.user_text import user_html
from apps.creators.models import Discipline, Genre, Skill
from apps.creators.tests.helpers import make_creator, make_user
from apps.pages.models import ContentPage
from apps.venues.tests.helpers import make_venue


class SearchLabelsTest(TestCase):
    def setUp(self):
        self.creator = make_creator(
            display_name="Ann Example", location="Oil City, PA", bio="", publish_status="published")
        jeweler, _ = Discipline.objects.get_or_create(slug="jeweler", defaults={"name": "Jeweler"})
        genre, _ = Genre.objects.get_or_create(slug="americana", defaults={"name": "Americana"})
        skill, _ = Skill.objects.get_or_create(
            slug="stone-setting", defaults={"name": "Stone Setting", "discipline": jeweler})
        self.creator.disciplines.add(jeweler)
        self.creator.genres.add(genre)
        self.creator.skills.add(skill)

    def found(self, query, url="search"):
        return "Ann Example" in self.client.get(reverse(url), {"q": query}).content.decode()

    def test_creators_are_found_by_what_they_do(self):
        for query in ("jeweler", "Jewelers", "americana", "stone setting", "jeweler oil city", "jeweler americana"):
            self.assertTrue(self.found(query), query)
            self.assertTrue(self.found(query, "creators:directory"), query)
        for query in ("jeweler franklin", "potter", "je"):
            self.assertFalse(self.found(query), query)

    def test_only_published_creators(self):
        self.creator.publish_status = "draft"
        self.creator.save()
        self.assertFalse(self.found("jeweler"))

    def test_others_are_added_after_a_match_by_name(self):
        make_creator(display_name="Jeweler Joe", publish_status="published")
        for url in ("search", "creators:directory"):
            page = self.client.get(reverse(url), {"q": "jeweler"}).content.decode()
            self.assertLess(page.index("Jeweler Joe"), page.index("Ann Example"), url)

    def test_venues_are_found_by_their_kind(self):
        make_venue(name="The Back Room", venue_type="gallery", publish_status="published")
        self.assertContains(self.client.get(reverse("search"), {"q": "galleries"}), "The Back Room", count=0)
        self.assertContains(self.client.get(reverse("search"), {"q": "gallery"}), "The Back Room")


class LinksTest(SimpleTestCase):
    def test_addresses_become_links(self):
        for text, expected in (
            ("See www.example.com.", '<a href="http://www.example.com" rel="nofollow">www.example.com</a>.'),
            ("<p>https://a.example/?x=1&amp;y=2</p>", 'href="https://a.example/?x=1&amp;y=2"'),
        ):
            self.assertIn(expected, user_html(text))

    def test_the_rest_is_left_alone(self):
        for text in (
            '<p><a href="https://a.example">https://a.example</a> Rock &amp; Roll</p>',
            "<p>Write &lt;p&gt; first. Then &lt;script&gt;alert(1)&lt;/script&gt;.</p>",
            '<p title="www.example.com">Dr. No</p>',
        ):
            self.assertEqual(user_html(text), text)

    def test_codes_cannot_become_tags(self):
        shown = user_html("www.a.example/&quot;&gt;&lt;img src=x onerror=alert(1)&gt;")
        self.assertNotIn("<img", shown)
        self.assertNotIn('""', shown)


class PostLinkTest(TestCase):
    def test_links_in_posts_work_and_tags_do_not(self):
        post = CommunityPost.objects.create(
            author=make_user(), title="Hi", body="https://a.example/x\n<script>bad()</script>")
        page = self.client.get(reverse("community:detail", args=[post.pk]))
        self.assertContains(page, '<a href="https://a.example/x" rel="nofollow">')
        self.assertNotContains(page, "<script>bad()")


class GuessedAddressTest(TestCase):
    def test_they_lead_somewhere(self):
        for path, target in (
            ("/login/?next=/events/", "/accounts/login/?next=/events/"), ("/signup/", "/accounts/signup/"),
            ("/register/", "/accounts/signup/"), ("/contact/", "/feedback/"),
        ):
            response = self.client.get(path)
            self.assertEqual((response.status_code, response["Location"]), (302, target))

    def test_a_hub_can_have_its_own_contact_page(self):
        root = Site.objects.get(is_default_site=True).root_page
        root.add_child(instance=ContentPage(title="Write to us", slug="contact"))
        self.assertContains(self.client.get("/contact/"), "Write to us")
