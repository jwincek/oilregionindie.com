"""The short note on a venue's page, for specials and the like."""
from datetime import timedelta

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.core.models import BlockedWord, Notification

from .helpers import make_user, make_venue


class WhatsOnNowTest(TestCase):
    def setUp(self):
        self.owner = make_user()
        self.venue = make_venue(user=self.owner)
        self.url = reverse("venues:whats_on_now", args=[self.venue.slug])
        self.today = timezone.localdate()
        self.client.force_login(self.owner)

    def save(self, text="Half-price pie", until=None):
        return self.client.post(
            self.url, {"now_text": text, "now_until": until or self.today.isoformat()})

    def page(self):
        self.client.logout()
        return self.client.get(self.venue.get_absolute_url())

    def test_the_note_is_shown_through_its_last_day(self):
        self.assertRedirects(self.save("Pie <b>&</b>\r\nsoup"), self.venue.get_absolute_url())
        self.assertContains(self.page(), "Pie &lt;b&gt;&amp;&lt;/b&gt;<br>soup")
        type(self.venue).objects.update(now_until=self.today - timedelta(days=1))
        self.assertNotContains(self.page(), "soup")

    def test_it_stays_on_the_venue_page(self):
        self.venue.followers.add(make_user().profile)
        self.save("Zucchini fritters")
        self.client.logout()
        for path in ("/venues/", "/search/?q=zucchini", "/events/", "/map/", "/feeds/events/"):
            with self.subTest(path=path):
                self.assertNotContains(self.client.get(path, follow=True), "fritters")
        self.assertFalse(Notification.objects.exists())

    def test_an_empty_message_takes_it_down(self):
        self.save()
        self.client.post(self.url, {"now_text": "", "now_until": ""})
        self.venue.refresh_from_db()
        self.assertEqual((self.venue.now_text, self.venue.now_until), ("", None))

    def test_the_last_day_has_to_be_soon(self):
        for days in (-1, 32):
            with self.subTest(days=days):
                r = self.save(until=(self.today + timedelta(days=days)).isoformat())
                self.assertContains(r, "Choose a day from today to")
        self.assertContains(
            self.client.post(self.url, {"now_text": "Pie"}), "Choose the last day")

    def test_blocked_words_are_refused(self):
        BlockedWord.objects.create(word="badword")
        self.assertContains(self.save("badword pie"), "Code of Conduct")

    def test_only_the_owner_and_managers(self):
        self.client.force_login(make_user())
        self.assertEqual(self.save().status_code, 403)
        manager = make_user()
        self.venue.managers.add(manager)
        self.client.force_login(manager)
        self.assertEqual(self.save().status_code, 302)
