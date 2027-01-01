"""Nobody passes as the site's staff, another member, or somebody's page."""

from django.contrib.auth import get_user_model
from django.core import mail
from django.test import SimpleTestCase, TestCase, override_settings
from django.urls import reverse

from apps.community.models import CommunityPost
from apps.core.models import ProfileChange, Report
from apps.core.names import name_key, remove_invisible, sounds_official
from apps.creators.models import CreatorProfile
from apps.creators.tests.helpers import make_creator, make_user
from apps.events.models import Event, EventSlot
from apps.events.tests.helpers import make_event
from apps.venues.tests.helpers import make_venue

User = get_user_model()


@override_settings(WAGTAIL_SITE_NAME="Example Arts Hub")
class NameRulesTest(SimpleTestCase):
    def test_official_names(self):
        for name in ("admin", "Admin2", "site_admin", "Hub Staff", "hubstaff", "Support", "The Moderator", "Moderators",
                     "Example Arts Hub", "example-arts-hub news", "Ex\u200bample Arts Hub"):
            self.assertTrue(sounds_official(name), name)
        for name in ("Ann", "Badminton Bob", "Modern Lovers", "Supporting Cast", "Staff Sgt. Pepper", "The Roots",
                     "Team Spirit", "李小龍", "Hubert", "Hub City Stompers", "1987"):
            self.assertFalse(sounds_official(name), name)

    def test_invisible_characters(self):
        for text, expected in (
            ("A\u200bnn", "Ann"), ("\u202eBand", "Band"), ("\u200b", ""), ("\u200d \u3164", ""), ("a\n\tb", "a\n\tb"),
            ("👩\u200d🎤", "👩\u200d🎤"), ("Zoë 李", "Zoë 李"), ("&#8238;", "&#8238;"),
        ):
            self.assertEqual(remove_invisible(text), expected)
        self.assertEqual(remove_invisible("<p>a&#8238;b&#x200B;c &amp; d</p>", is_html=True), "<p>abc &amp; d</p>")

    def test_same_name(self):
        self.assertEqual(name_key("The Example-Band!"), name_key("the  example band"))


class SignupNameTest(TestCase):
    def signup(self, username):
        self.client.logout()
        response = self.client.post(reverse("account_signup"), {
            "email": f"new{User.objects.count()}@example.com", "username": username,
            "password1": "Journey-pass-1", "password2": "Journey-pass-1"})
        return response, User.objects.filter(username=username).exists()

    def test_names_that_are_taken_or_sound_official(self):
        cleo = make_user(username="c1")
        cleo.profile.display_name = "Cleo Example"
        cleo.profile.save()
        for username, reason in (
            ("moderator", "runs the site"), ("CleoExample", "Someone else"), ("c1.", "Someone else"),
            ("...", "at least one letter"),
        ):
            response, made = self.signup(username)
            self.assertFalse(made, username)
            self.assertContains(response, reason)
        self.assertTrue(self.signup("ann_1987")[1])

    @override_settings(ADMINS=[("Admin", "admin@example.com")])
    def test_a_band_can_sign_up_with_the_name_of_its_page(self):
        band = make_creator(display_name="The Example Band", publish_status="published")
        band.user = None
        band.save()
        make_creator(display_name="Quiet Draft", publish_status="draft")
        make_venue(user=make_user(), name="Example Hall", publish_status="published")
        for username, status in (("The_Example_Band", "not claimed yet"), ("example.hall@example.com", "run by another account")):
            mail.outbox.clear()
            with self.captureOnCommitCallbacks(execute=True):
                self.assertTrue(self.signup(username)[1], username)
            report = Report.objects.get(content_id=str(User.objects.get(username=username).pk))
            self.assertEqual(report.content_type, "user")
            self.assertIn(status, report.reason)
            alert = next(m for m in mail.outbox if "check a user" in m.subject)
            self.assertIn(f"username {username}", alert.body)
        self.assertIn(band.get_absolute_url(), Report.objects.earliest("created_at").reason)
        for username in ("quietdraft", "somebody_else"):
            self.assertTrue(self.signup(username)[1], username)
        self.assertEqual(Report.objects.count(), 2)

    def test_staff_can_be_called_admin(self):
        staff = make_user(is_staff=True)
        self.client.force_login(staff)
        self.client.post(reverse("preferences"), {"display_name": "Hub Admin"})
        staff.profile.refresh_from_db()
        self.assertEqual(staff.profile.display_name, "Hub Admin")


@override_settings(ADMINS=[("Admin", "admin@example.com")])
class SamePageNameTest(TestCase):
    def submitted(self, name):
        owner = make_user()
        page = make_creator(user=owner, display_name=name, publish_status="draft")
        self.client.force_login(owner)
        mail.outbox.clear()
        self.client.post(reverse("creators:submit_for_review", args=[page.slug]))
        return mail.outbox[0].body

    def test_admins_are_told_when_a_new_page_shares_a_name(self):
        hall = make_venue(name="Example Hall", publish_status="published")
        body = self.submitted("example hall!")
        self.assertIn("Another page has this name", body)
        self.assertIn(hall.get_absolute_url(), body)
        self.assertNotIn("Another page", self.submitted("Somebody New"))

    def test_and_when_a_public_page_takes_one(self):
        make_creator(display_name="First Act", publish_status="published")
        page = make_creator(user=make_user(), display_name="Second Act", publish_status="published")
        self.client.force_login(page.user)
        self.client.post(reverse("creators:edit", args=[page.slug]), {
            "display_name": "First Act", "profile_type": page.profile_type, "bio": "", "location": "Oil City"})
        self.assertIn("Another page already has this name", str(ProfileChange.objects.get().__dict__))


class HandTypedNameTest(TestCase):
    def setUp(self):
        self.user = make_user()
        self.client.force_login(self.user)
        self.band = make_creator(display_name="The Example Band", publish_status="published")
        make_venue(name="Example Hall", publish_status="published")

    def test_a_performer_on_the_hub_is_suggested(self):
        event = make_event(created_by=self.user)
        url = reverse("events:add_slot", args=[event.slug])
        data = {"guest_name": "the example band", "sort_order": "0", "status": "confirmed"}
        page = self.client.post(url, data)
        self.assertContains(page, "The Example Band is on the hub")
        self.assertContains(page, 'name="other_creator"')
        self.assertFalse(EventSlot.objects.exists())
        self.client.post(url, {**data, "other_creator": "on"})
        slot = EventSlot.objects.get()
        # Saving it again doesn't ask again.
        self.client.post(reverse("events:edit_slot", args=[event.slug, slot.pk]), {**data, "set_description": "Acoustic"})
        slot.refresh_from_db()
        self.assertEqual(slot.set_description, "Acoustic")
        self.client.post(url, {**data, "guest_name": "A Touring Act"})
        self.assertEqual(EventSlot.objects.count(), 2)

    def test_a_venue_on_the_hub_is_suggested(self):
        data = {"title": "Show", "event_type": "concert", "start_datetime": "2030-09-01T21:00", "is_free": "on",
                "location_name": "Example Hall"}
        page = self.client.post(reverse("events:create"), data)
        self.assertContains(page, "Example Hall is on the hub")
        self.assertContains(page, 'name="other_venue"')
        self.assertFalse(Event.objects.exists())
        self.client.post(reverse("events:create"), {**data, "other_venue": "on"})
        event = Event.objects.get()
        url = reverse("events:edit", args=[event.slug])
        self.assertNotContains(self.client.get(url), 'name="other_venue"')
        event.location_name = "Elsewhere"
        event.save()
        self.assertContains(self.client.post(url, data), 'name="other_venue"')


class InvisibleTextTest(TestCase):
    def test_removed_when_saved_and_not_enough_on_its_own(self):
        user = make_user()
        self.client.force_login(user)
        url = reverse("community:create")
        self.client.post(url, {"title": "\u202eHi", "body": "Hel\u200blo", "post_type": "discussion"})
        post = CommunityPost.objects.get()
        self.assertEqual((post.title, post.body), ("Hi", "Hello"))
        self.assertContains(
            self.client.post(url, {"title": "", "body": "\u2800\u200d", "post_type": "discussion"}), "This field is required")
        self.client.post(reverse("creators:setup"), {"display_name": "\u3164", "profile_type": "band", "bio": "x", "location": "x"})
        self.assertFalse(CreatorProfile.objects.filter(user=user).exists())
