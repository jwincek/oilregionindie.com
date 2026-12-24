"""Admins hear about changes to approved profiles, unless they switch it off."""

from datetime import timedelta
from io import BytesIO

from django.core import mail
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from PIL import Image

from apps.core.models import ModerationSettings, ProfileChange
from apps.core.profile_changes import watch_profile
from apps.core.tasks import prune_old_data
from apps.creators.models import CreatorProfile, CreatorSocialLink
from apps.creators.tests.helpers import make_creator, make_user
from apps.venues.tests.helpers import make_venue, make_venue_social_link


@override_settings(ADMINS=[("Admin", "admin@example.com")])
class ProfileChangeAlertTest(TestCase):
    def setUp(self):
        self.creator = make_creator(display_name="River Band", website="https://river.example")
        self.client.force_login(self.creator.user)

    def edit(self, **data):
        response = self.client.post(reverse("creators:edit"), {
            "display_name": "River Band", "profile_type": "individual",
            "location": "Oil City, PA", "home_region": "Venango County",
            "website": "https://river.example", **data,
        })
        self.assertEqual(response.status_code, 302)

    def test_name_and_website(self):
        self.edit(display_name="Cheap Pills", website="https://pills.example")
        change = ProfileChange.objects.get()
        self.assertEqual(change.details.splitlines(), [
            'Name: "River Band" is now "Cheap Pills"',
            "Link removed: Website: https://river.example",
            "Link added: Website: https://pills.example",
        ])
        self.assertEqual((change.profile, change.changed_by), (self.creator, self.creator.user))
        self.assertIn("Cheap Pills", mail.outbox[0].subject)
        self.assertIn("/moderationsettings/", mail.outbox[0].body)

    def test_images(self):
        def picture():
            data = BytesIO()
            Image.new("RGB", (20, 20)).save(data, "PNG")
            return SimpleUploadedFile("a.png", data.getvalue(), content_type="image/png")

        def details():
            return ProfileChange.objects.get().details.splitlines()

        self.edit(profile_image=picture())
        self.assertEqual(details(), ["Profile image added"])
        self.edit(profile_image=picture(), header_image=picture())
        self.assertEqual(details()[1:], ["Profile image changed", "Header image added"])
        for name in ("profile_image", "header_image"):
            self.addCleanup(getattr(self.creator, name).storage.delete,
                            getattr(CreatorProfile.objects.get(), name).name)

    def test_other_edits_are_quiet(self):
        self.edit(bio="A new bio", location="Franklin, PA")
        self.assertFalse(ProfileChange.objects.exists())

    def test_creator_links(self):
        self.client.post(reverse("creators:add_social_link"),
                         {"platform": "facebook", "url": "https://facebook.com/a", "sort_order": 0})
        link = CreatorSocialLink.objects.get()
        self.client.post(reverse("creators:edit_social_link", args=[link.pk]),
                         {"platform": "facebook", "url": "https://facebook.com/b", "sort_order": 0})
        self.client.post(reverse("creators:delete_social_link", args=[link.pk]))
        change = ProfileChange.objects.get()
        self.assertEqual(change.details.splitlines(), [
            "Link added: Facebook: https://facebook.com/a",
            "Link removed: Facebook: https://facebook.com/a",
            "Link added: Facebook: https://facebook.com/b",
            "Link removed: Facebook: https://facebook.com/b",
        ])
        self.assertEqual(len(mail.outbox), 1)

    def test_venue_links(self):
        venue = make_venue()
        manager = make_user()
        venue.managers.add(manager)
        self.client.force_login(manager)
        contact = {"contact_type": "booking", "method": "form", "value": "https://form.example",
                   "sort_order": 0}
        self.client.post(reverse("venues:add_contact", args=[venue.slug]), contact)
        self.assertFalse(ProfileChange.objects.exists())  # not public
        self.client.post(reverse("venues:edit_contact", args=[venue.slug, venue.contacts.get().pk]),
                         {**contact, "is_public": "on"})
        link = make_venue_social_link(venue)
        self.client.post(reverse("venues:delete_social_link", args=[venue.slug, link.pk]))
        change = ProfileChange.objects.get()
        self.assertEqual(change.details.splitlines(), [
            "Link added: Contact form: https://form.example",
            "Link removed: Facebook: https://facebook.com/example",
        ])
        self.assertEqual((change.profile, change.changed_by), (venue, manager))

    def test_email_again_after_a_day_or_once_checked(self):
        self.edit(display_name="B")
        self.edit(display_name="C")
        self.assertEqual(len(mail.outbox), 1)
        ProfileChange.objects.update(emailed_at=timezone.now() - timedelta(days=2))
        self.edit(display_name="D")
        self.assertEqual(len(mail.outbox), 2)
        ProfileChange.objects.update(is_checked=True)
        self.edit(display_name="E")
        self.assertEqual((len(mail.outbox), ProfileChange.objects.count()), (3, 2))

    def test_many_changes_keep_the_first_and_latest(self):
        change = ProfileChange(creator=self.creator)
        for n in range(80):
            change.add([f"line {n}"], self.creator.user)
        lines = change.details.splitlines()
        self.assertEqual((len(lines), lines[0], lines[-1]), (50, "line 0", "line 79"))

    def test_can_be_switched_off(self):
        settings = ModerationSettings.load()
        settings.alert_on_profile_changes = False
        settings.save()
        self.edit(display_name="Something Else")
        self.assertFalse(ProfileChange.objects.exists())
        self.assertEqual(mail.outbox, [])

    def test_unapproved_profiles_and_staff_are_quiet(self):
        CreatorProfile.objects.update(publish_status="pending")
        self.edit(display_name="Draft Name")
        CreatorProfile.objects.update(publish_status="published")
        with watch_profile(self.creator, make_user(is_staff=True)):
            CreatorProfile.objects.update(display_name="Fixed By Staff")
        self.assertFalse(ProfileChange.objects.exists())

    def test_works_without_admin_emails(self):
        with override_settings(ADMINS=[]):
            self.edit(display_name="B")
        self.assertTrue(ProfileChange.objects.exists())

    def test_admin_pages(self):
        self.edit(display_name="<b>New Name</b>")
        change = ProfileChange.objects.get()
        self.client.force_login(make_user(is_staff=True, is_superuser=True))
        dashboard = self.client.get(reverse("admin_dashboard"))
        self.assertContains(dashboard, "&lt;b&gt;New Name")
        self.assertContains(dashboard, "Turn alerts off")
        changelist = reverse("admin:core_profilechange_changelist")
        self.assertEqual(self.client.get(changelist).status_code, 200)
        self.assertEqual(self.client.get(
            reverse("admin:core_profilechange_change", args=[change.pk])).status_code, 200)
        self.client.post(changelist, {"action": "mark_checked", "_selected_action": [change.pk]})
        self.assertNotContains(self.client.get(reverse("admin_dashboard")), "New Name")
        self.assertEqual(self.client.get(
            reverse("wagtailsettings:edit", args=["core", "moderationsettings"]), follow=True,
        ).status_code, 200)

    def test_old_changes_are_pruned(self):
        self.edit(display_name="B")
        prune_old_data()
        self.assertTrue(ProfileChange.objects.exists())
        ProfileChange.objects.update(updated_at=timezone.now() - timedelta(days=200))
        prune_old_data()
        self.assertFalse(ProfileChange.objects.exists())
