"""
Hardened community word filter (issue #91): leetspeak folding, separator
tolerance, and word-boundary anchoring to avoid the Scunthorpe problem.
"""
import time

from django.contrib.auth.models import User
from django.core import mail
from django.core.cache import cache
from django.test import TestCase, override_settings

from apps.community.models import CommunityPost
from apps.core.models import BlockedWord, Report
from apps.core.word_filter import ask_for_review
from apps.creators.forms import CreatorProfileForm
from apps.creators.models import MediaItem
from apps.creators.tests.helpers import make_creator
from apps.events.forms import BookingRequestForm, BookingResponseForm


class WordFilterTest(TestCase):
    def setUp(self):
        BlockedWord.objects.create(word="molly")

    def _hit(self, text):
        return "molly" in BlockedWord.check_content(text)

    def test_plain_match(self):
        self.assertTrue(self._hit("got any molly tonight"))

    def test_leetspeak_folded(self):
        self.assertTrue(self._hit("got any m0lly"))  # 0 -> o

    def test_symbol_folding(self):
        BlockedWord.objects.create(word="hash")
        self.assertIn("hash", BlockedWord.check_content("h@sh"))  # @ -> a

    def test_separator_gap_evasion(self):
        self.assertTrue(self._hit("m o l l y"))
        self.assertTrue(self._hit("m.o.l.l.y"))
        self.assertTrue(self._hit("m-o-l-l-y"))

    def test_no_match_when_absent(self):
        self.assertFalse(self._hit("just having a coffee"))

    def test_inactive_words_ignored(self):
        BlockedWord.objects.filter(word="molly").update(is_active=False)
        self.assertFalse(self._hit("molly"))

    def test_empty_text(self):
        self.assertEqual(BlockedWord.check_content(""), [])


class ScunthorpeTest(TestCase):
    """Boundary anchoring must not flag innocent substrings."""

    def setUp(self):
        BlockedWord.objects.create(word="ass")

    def test_does_not_match_inner_substring(self):
        self.assertEqual(BlockedWord.check_content("this is a classic case"), [])
        self.assertEqual(BlockedWord.check_content("assassin"), [])

    def test_still_matches_the_actual_word(self):
        self.assertIn("ass", BlockedWord.check_content("don't be an ass"))
        self.assertIn("ass", BlockedWord.check_content("a.s.s"))


class RealisticTextTest(TestCase):
    def assertFinds(self, word, *texts):
        BlockedWord.objects.all().delete()
        BlockedWord.objects.create(word=word)
        for text in texts:
            with self.subTest(word=word, text=text):
                self.assertEqual(BlockedWord.check_content(text), [word])

    def assertIgnores(self, word, *texts):
        BlockedWord.objects.all().delete()
        BlockedWord.objects.create(word=word)
        for text in texts:
            with self.subTest(word=word, text=text):
                self.assertEqual(BlockedWord.check_content(text), [])

    def test_innocent_text_is_left_alone(self):
        self.assertIgnores("hell", "he'll be there", "He\u2019ll play", "hello", "shell")
        self.assertIgnores("shell", "she'll play at 8", "she\u2019ll")
        self.assertIgnores("ass", "455 Main Street", "Suite 455", "1,455 people", "45 S Main St",
                           "Unit 45-S", "as s'mores go", "$4.55", "Was S. Smith there?", "as")
        self.assertIgnores("god", "a good show")

    def test_usual_ways_around_it(self):
        self.assertFinds("ass", "You ass!", "what an ass!!", "a$$", "4ss", "a55", "asses", "aaass", "@ss", "_ass_")
        self.assertFinds("molly", "mollys", "mollies", "molllly", "m\u00f3lly", "m\u043elly",
                         "\uff4d\uff4f\uff4c\uff4c\uff59", "mo\u200blly", "mol-ly", "M O L L Y")
        self.assertFinds("idiot", "1d10t", "idi0ts", "!diot")

    def test_phrases_and_numbers(self):
        self.assertFinds("go away", "please go away now", "go  away", "go-away", "goaway")
        self.assertIgnores("go away", "go far away")
        self.assertFinds("1488", "call 1488")
        self.assertIgnores("1488", "14880")

    def test_nobody_can_make_it_slow(self):
        BlockedWord.objects.bulk_create(
            BlockedWord(word=w) for w in ("hiiii", "illicit", "ass", "aaa bbb ccc", "mississippi"))
        for text in ("i!" * 10_000, "a " * 10_000, "s-" * 10_000, "a" * 20_000, "1-" * 10_000, "aaa   " * 3_000):
            started = time.monotonic()
            BlockedWord.check_content(text)
            self.assertLess(time.monotonic() - started, 2, text[:10])


@override_settings(ADMINS=[("Admin", "admin@example.com")])
class AllowAndReviewTest(TestCase):
    def setUp(self):
        cache.clear()  # the email limit is cache-backed
        self.addCleanup(cache.clear)
        BlockedWord.objects.create(word="grumble", action=BlockedWord.Action.REVIEW)
        BlockedWord.objects.create(word="forbidden")
        self.creator = make_creator()
        self.client.force_login(self.creator.user)

    def post(self, body, title="Hi"):
        with self.captureOnCommitCallbacks(execute=True):
            self.client.post("/community/new/", {"title": title, "body": body, "post_type": "discussion"})

    def test_posted_and_reported(self):
        self.post("a Grumbles post")
        post = CommunityPost.objects.get()
        report = Report.objects.get()
        self.assertEqual((report.content_type, report.content_id), ("post", str(post.pk)))
        self.assertEqual(report.content_url, post.get_absolute_url())
        self.assertIn("grumble", report.reason)
        self.assertIn("a Grumbles post", report.reason)
        self.assertEqual(mail.outbox[0].to, ["admin@example.com"])
        self.assertIn(post.get_absolute_url(), mail.outbox[0].body)
        self.assertNotIn("a Grumbles post", mail.outbox[0].body)
        # Editing something else doesn't report it again. A new use does.
        edit = f"/community/{post.pk}/edit/"
        self.client.post(edit, {"title": "Hello", "body": post.body, "post_type": "discussion"})
        self.assertEqual(Report.objects.count(), 1)
        self.client.post(edit, {"title": "Grumble", "body": post.body, "post_type": "discussion"})
        self.assertEqual(Report.objects.count(), 2)

    def test_refused_text_is_not_saved_and_names_the_word(self):
        r = self.client.post("/community/new/", {
            "title": "Hi", "body": "forbiddens and grumble", "post_type": "discussion"})
        self.assertContains(r, "forbiddens")
        self.assertContains(r, "content that isn&#x27;t allowed")
        self.assertFalse(CommunityPost.objects.exists() or Report.objects.exists())

    def test_part_of_a_page_points_to_the_page(self):
        item = MediaItem(creator=self.creator, title="grumble")
        item._words_to_review = ({"grumble"}, "grumble")
        item.save()
        report = Report.objects.get()
        self.assertEqual((report.content_type, report.content_url), ("profile", self.creator.get_absolute_url()))

    def test_formatting_does_not_hide_a_word(self):
        for text in ("for<b></b>bidden", "forbid<i>den</i>", "f&#111;rbidden", "<p>forbidden</p>"):
            with self.subTest(text=text):
                form = CreatorProfileForm(data={"bio": text})
                form.is_valid()
                self.assertIn("isn't allowed", form.errors["bio"][0])

    def test_private_messages_are_never_copied(self):
        form = BookingRequestForm(data={
            "event_type": "concert", "preferred_dates": "Friday", "message": "a grumble"})
        self.assertTrue(form.is_valid(), form.errors)
        self.assertFalse(hasattr(form.instance, "_words_to_review"))
        self.assertFalse(BookingResponseForm(data={"action": "accept", "response_message": "forbidden"}).is_valid())
        self.assertTrue(BookingResponseForm(data={"action": "accept", "response_message": "grumble"}).is_valid())

    def test_a_flood_sends_few_emails(self):
        for number in range(15):
            with self.captureOnCommitCallbacks(execute=True):
                ask_for_review("post", number, "/x/", {"grumble"}, "text")
        self.assertEqual(Report.objects.count(), 15)
        self.assertEqual(len(mail.outbox), 10)


class UsernameTest(TestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        BlockedWord.objects.create(word="grumble", action=BlockedWord.Action.REVIEW)
        BlockedWord.objects.create(word="forbidden")

    def join(self, username):
        return self.client.post("/accounts/signup/", {
            "email": f"{username}@example.com", "username": username,
            "password1": "Journey-pass-1", "password2": "Journey-pass-1"})

    def test_checked_at_signup(self):
        self.assertContains(self.join("forbidden_one"), "isn&#x27;t allowed")
        self.assertEqual(self.join("grumble_one").status_code, 302)
        report = Report.objects.get()
        self.assertEqual(report.content_type, "user")
        self.assertIn("grumble_one", report.reason)


class BlockedWordToolsTest(TestCase):
    URL = "/django-admin/core/blockedword/tools/"

    def setUp(self):
        self.client.force_login(User.objects.create_superuser("boss", "boss@example.com", "pw"))
        BlockedWord.objects.create(word="Known")

    def test_add_many(self):
        self.client.post(self.URL, {"words": "one\n two \n\nknown\nONE", "action": "review", "add": "1"})
        self.assertEqual(
            list(BlockedWord.objects.filter(action="review").values_list("word", flat=True)), ["ONE", "two"])

    def test_useless_words_are_refused(self):
        r = self.client.post(self.URL, {"words": "fine\n!!\nx", "action": "review", "add": "1"})
        self.assertContains(r, "Check: !!, x")
        self.assertEqual(BlockedWord.objects.count(), 1)

    def test_try_without_saving(self):
        r = self.client.post(self.URL, {"words": "novel", "action": "review", "sample": "knowns, novels", "try": "1"})
        self.assertContains(r, "<strong>knowns</strong>")
        self.assertContains(r, "<strong>novels</strong>")
        self.assertEqual(BlockedWord.objects.count(), 1)
        self.assertContains(self.client.post(self.URL, {"action": "review", "sample": "ok", "try": "1"}), "Nothing found")

    def test_only_for_admins(self):
        self.client.force_login(User.objects.create_user("staff", is_staff=True))
        self.assertEqual(self.client.get(self.URL).status_code, 403)

    def test_linked_from_the_list(self):
        self.assertContains(self.client.get("/django-admin/core/blockedword/"), self.URL)
