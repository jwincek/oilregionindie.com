"""The helpers that several apps share, and the rules they enforce for all of them."""

from unittest import mock

from django.contrib.auth.models import User
from django.core import mail
from django.db.models import Q
from django.test import TestCase, override_settings

from apps.commerce.forms import ProductForm, ProductGroupForm
from apps.core.mail import mail_site_admins, send_site_mail
from apps.core.models import BlockedWord, ModerationEvent
from apps.core.money import dollars
from apps.core.search import search_or_contains
from apps.creators.forms import CreatorProfileForm
from apps.creators.models import CreatorProfile
from apps.creators.tests.helpers import make_creator
from apps.events.forms import EventForm
from apps.venues.forms import VenueProfileForm
from apps.venues.tests.helpers import make_venue


@override_settings(WAGTAIL_SITE_NAME="Test Hub")
class SiteMailTest(TestCase):
    def test_site_name_is_added(self):
        send_site_mail("Hello", "Body", ["a@example.com"])
        send_site_mail("Hello", "Body", ["a@example.com"], signed=True)
        self.assertEqual([m.subject for m in mail.outbox], ["[Test Hub] Hello"] * 2)
        self.assertEqual([m.body for m in mail.outbox], ["Body", "Body\n\nTest Hub"])

    def test_admins_are_optional(self):
        with override_settings(ADMINS=[]):
            mail_site_admins("Hello", "Body")
        self.assertEqual(mail.outbox, [])
        with override_settings(ADMINS=[("A", "a@example.com"), ("B", "b@example.com")]):
            mail_site_admins("Hello", "Body")
        self.assertEqual(mail.outbox[0].to, ["a@example.com", "b@example.com"])


class RichTextFormsTest(TestCase):
    """Every form with a formatted text box checks its words and cleans its HTML."""

    FORMS = [
        (CreatorProfileForm, "bio"), (VenueProfileForm, "description"), (EventForm, "description"),
        (ProductForm, "description"), (ProductGroupForm, "description"),
    ]

    def submit(self, form_class, field, text):
        form = form_class(data={field: text})
        form.is_valid()
        return form

    def test_html_is_cleaned(self):
        for form_class, field in self.FORMS:
            with self.subTest(form=form_class.__name__):
                form = self.submit(form_class, field, "<b>Hi</b><script>alert(1)</script>")
                self.assertIn("<b>Hi</b>", form.cleaned_data[field])
                self.assertNotIn("<script", form.cleaned_data[field])

    def test_blocked_words_and_long_text_are_refused(self):
        BlockedWord.objects.create(word="forbidden")
        for form_class, field in self.FORMS:
            with self.subTest(form=form_class.__name__):
                form = self.submit(form_class, field, "A forbidden word")
                self.assertIn("isn't allowed", form.errors[field][0])
                self.assertIn("too long", self.submit(form_class, field, "a" * 200_000).errors[field][0])


class SearchTest(TestCase):
    def test_a_failing_index_falls_back(self):
        make_creator(display_name="Findable")
        with mock.patch("apps.core.search.get_search_backend", side_effect=RuntimeError):
            found = search_or_contains(
                CreatorProfile.objects.all(), "indabl", Q(display_name__icontains="indabl"))
        self.assertEqual([c.display_name for c in found], ["Findable"])


class SuppressActionTest(TestCase):
    def test_both_kinds_are_hidden_and_logged(self):
        self.client.force_login(User.objects.create_superuser("boss", "boss@example.com", "pw"))
        for profile, url, target in (
            (make_creator(), "creators/creatorprofile", "creator"),
            (make_venue(), "venues/venueprofile", "venue"),
        ):
            with self.subTest(target=target):
                self.client.post(f"/django-admin/{url}/", {
                    "action": "suppress_profiles", "_selected_action": [profile.pk]})
                profile.refresh_from_db()
                self.assertEqual(profile.publish_status, "suppressed")
                self.assertTrue(ModerationEvent.objects.filter(target=f"{target}:{profile.slug}").exists())


class MoneyTest(TestCase):
    def test_dollars(self):
        self.assertEqual([dollars(c) for c in (0, 5, 1250, 100000)], ["$0.00", "$0.05", "$12.50", "$1000.00"])
