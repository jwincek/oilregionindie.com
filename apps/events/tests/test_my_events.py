"""The "My events" page: an organizer's drafts, upcoming, and past events."""

from datetime import timedelta

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.events.models import Event

from .helpers import make_creator, make_event, make_past_event, make_user, make_venue


class MyEventsTest(TestCase):
    url = reverse("events:my_events")

    def setUp(self):
        self.user = make_user()
        self.client.force_login(self.user)

    def test_requires_login(self):
        self.client.logout()
        self.assertEqual(self.client.get(self.url).status_code, 302)

    def test_empty_page(self):
        self.assertContains(self.client.get(self.url), "created any events yet")

    def test_events_are_grouped(self):
        draft = make_event(self.user, title="Draft", is_published=False)
        old_draft = make_past_event(self.user, title="Old draft", is_published=False)
        soon = make_event(self.user, title="Soon")
        under_way = make_event(
            self.user, title="Under way",
            start_datetime=timezone.now() - timedelta(hours=1),
            end_datetime=timezone.now() + timedelta(hours=1))
        past = make_past_event(self.user, title="Past")
        make_event(title="Someone else's")

        response = self.client.get(self.url)
        self.assertEqual(list(response.context["drafts"]), [old_draft, draft])
        self.assertEqual(list(response.context["upcoming"]), [under_way, soon])
        self.assertEqual(list(response.context["past_page"]), [past])
        self.assertContains(response, reverse("events:edit", args=[draft.slug]))
        self.assertContains(response, reverse("events:duplicate", args=[draft.slug]))

    def test_past_events_are_paged(self):
        for n in range(21):
            make_past_event(self.user, title=f"Past {n}")
        self.assertEqual(len(self.client.get(self.url).context["past_page"]), 20)
        self.assertEqual(len(self.client.get(self.url, {"page": 2}).context["past_page"]), 1)

    def test_list_matches_edit_permission(self):
        creator, venue = make_creator(), make_venue()
        managed_creator, managed_venue = make_creator(), make_venue()
        managed_creator.managers.add(self.user, make_user())
        managed_venue.managers.add(self.user, make_user())
        make_event(self.user)
        make_event(organizing_creator=creator)
        make_event(organizing_venue=venue)
        make_event(organizing_creator=managed_creator, organizing_venue=managed_venue)
        # Hosting an event is not the same as organizing it.
        make_event(venue=managed_venue)
        for user in (self.user, creator.user, venue.user, make_user()):
            listed = list(Event.editable_by(user))
            allowed = [e for e in Event.objects.all() if e.can_be_edited_by(user)]
            self.assertCountEqual(listed, allowed)
        self.assertEqual(Event.editable_by(self.user).count(), 2)
