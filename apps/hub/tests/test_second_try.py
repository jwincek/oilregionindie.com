"""What someone finds when a form didn't go right the first time."""

import json
from datetime import timedelta

from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from apps.creators.tests.helpers import make_genre, make_skill
from apps.events.models import Event
from apps.events.tests.helpers import make_creator, make_event, make_user

WARNING = "has passed, so it won"


class RejectedProfileTest(TestCase):
    def setUp(self):
        self.user = make_user()
        self.client.force_login(self.user)
        self.skill, self.genre = make_skill(name="Zither"), make_genre(name="Zydeco")

    def send(self, url):
        return self.client.post(url, {
            "display_name": "", "profile_type": "individual",
            "skills": [self.skill.pk], "genres": [self.genre.pk],
        })

    def assertKept(self, page):
        self.assertEqual(page.status_code, 200)
        self.assertEqual(json.loads(page.context["selected_skills_json"]), [str(self.skill.pk)])
        self.assertEqual(json.loads(page.context["selected_genres_json"]), [str(self.genre.pk)])

    def test_a_new_profile_keeps_the_choices(self):
        page = self.send(reverse("creators:setup"))
        self.assertKept(page)
        self.assertContains(page, 'aria-invalid="true"')  # finds the step to open

    def test_an_edited_profile_keeps_the_new_choices(self):
        profile = make_creator(user=self.user)
        profile.skills.add(make_skill(name="Old one"))
        self.assertKept(self.send(reverse("creators:edit")))

    def test_an_unsent_form_shows_what_is_saved(self):
        profile = make_creator(user=self.user)
        profile.skills.set([self.skill])
        profile.genres.set([self.genre])
        self.assertKept(self.client.get(reverse("creators:edit")))


class PastEventWarningTest(TestCase):
    def setUp(self):
        self.user = make_user()
        make_creator(user=self.user)
        self.client.force_login(self.user)

    def form(self, days):
        start = timezone.localtime() + timedelta(days=days)
        return {"title": "Show", "event_type": "concert", "is_free": "on", "is_published": "on",
                "start_datetime": start.strftime("%Y-%m-%dT%H:%M")}

    def test_a_past_date_is_saved_with_a_warning(self):
        page = self.client.post(reverse("events:create"), self.form(-400), follow=True)
        self.assertContains(page, WARNING)
        self.assertTrue(Event.objects.filter(title="Show").exists())

    def test_a_future_date_has_none(self):
        page = self.client.post(reverse("events:create"), self.form(40), follow=True)
        self.assertNotContains(page, WARNING)

    def test_a_date_far_ahead_or_a_very_long_event_is_questioned(self):
        for days, lasts, expected in (
            (900, None, "more than two years from now"), (10, 500, "more than a year, and will be listed until"),
            (700, 300, None),
        ):
            data = self.form(days)
            if lasts:
                data["end_datetime"] = self.form(days + lasts)["start_datetime"]
            page = self.client.post(reverse("events:create"), data, follow=True)
            self.assertEqual("If that&#x27;s a mistake, edit the event" in page.content.decode(), bool(expected))
            if expected:
                self.assertContains(page, expected)

    def test_editing_an_old_event_warns_only_if_the_date_changed(self):
        start = timezone.localtime().replace(second=0, microsecond=0) - timedelta(days=90)
        event = make_event(created_by=self.user, start_datetime=start)
        url = reverse("events:edit", args=[event.slug])
        same = {**self.form(0), "start_datetime": start.strftime("%Y-%m-%dT%H:%M")}
        self.assertNotContains(self.client.post(url, same, follow=True), WARNING)
        event.refresh_from_db()
        self.assertContains(
            self.client.post(reverse("events:edit", args=[event.slug]), self.form(-10), follow=True), WARNING)


class OutOfDatePageTest(TestCase):
    def test_it_explains_what_to_do(self):
        page = Client(enforce_csrf_checks=True).post(reverse("account_login"), {"login": "a", "password": "b"})
        self.assertContains(page, "That page was out of date", status_code=403)
        self.assertContains(page, "reload the page", status_code=403)
