"""Work marked Mature is sent only to members who say they're 18 or older."""

from django.core import mail
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse

from apps.core.models import Report
from apps.creators.models import MediaItem

from .helpers import make_creator, make_media_item, make_user

COVER = "This work is for adults."


class MatureWorkTest(TestCase):
    def setUp(self):
        self.creator = make_creator(publish_status="published")
        self.item = make_media_item(
            self.creator, title="Figure Study", media_type=MediaItem.MediaType.IMAGE,
            file="creators/media/figure.png", description="Charcoal on paper", is_mature=True,
        )
        self.embed = make_media_item(
            self.creator, title="Short Film", media_type=MediaItem.MediaType.EMBED,
            embed_html='<iframe src="https://player.vimeo.com/video/123456"></iframe>', is_mature=True,
        )
        self.url = self.creator.get_absolute_url()
        self.viewer = make_user()

    def assertCovered(self, response):
        self.assertContains(response, COVER, count=2)
        self.assertContains(response, "Figure Study")
        for hidden in ("figure.png", "Charcoal on paper", "video/123456"):
            self.assertNotContains(response, hidden)

    def assertShown(self, response):
        self.assertNotContains(response, COVER)
        for shown in ("figure.png", "Charcoal on paper", "video/123456"):
            self.assertContains(response, shown)

    def test_signed_out_visitors_are_asked_to_sign_in(self):
        response = self.client.get(self.url)
        self.assertCovered(response)
        self.assertNotContains(response, reverse("show_mature"))

    def test_members_see_it_only_after_saying_they_are_18(self):
        self.client.force_login(self.viewer)
        self.assertCovered(self.client.get(self.url))
        target = f"{self.url}#work-{self.item.pk}"
        self.assertRedirects(
            self.client.post(reverse("show_mature"), {"next": target}), target, fetch_redirect_response=False,
        )
        self.assertShown(self.client.get(self.url))

    def test_the_choice_can_be_turned_off_and_leaves_no_history(self):
        profile = self.viewer.profile
        profile.shows_mature = True
        profile.save()
        self.client.force_login(self.viewer)
        self.client.post(reverse("preferences"), {"email_digest": "1"})
        self.assertCovered(self.client.get(self.url))
        self.assertFalse(hasattr(profile.history.first(), "shows_mature"))

    def test_the_way_back_stays_on_this_site(self):
        self.client.force_login(self.viewer)
        for url in ("https://evil.example/", "//evil.example/", ""):
            self.assertRedirects(
                self.client.post(reverse("show_mature"), {"next": url}), "/", fetch_redirect_response=False,
            )

    def test_looking_at_the_address_does_not_count_as_saying_so(self):
        self.client.force_login(self.viewer)
        self.assertEqual(self.client.get(reverse("show_mature")).status_code, 405)
        self.viewer.profile.refresh_from_db()
        self.assertFalse(self.viewer.profile.shows_mature)

    def test_owners_see_their_own(self):
        self.client.force_login(self.creator.user)
        self.assertShown(self.client.get(self.url))

    def test_other_work_is_not_covered(self):
        MediaItem.objects.update(is_mature=False)
        self.assertShown(self.client.get(self.url))


class MarkingTest(TestCase):
    def setUp(self):
        self.creator = make_creator(publish_status="published")
        self.client.force_login(self.creator.user)

    def test_creators_can_mark_work_without_alerting_anyone(self):
        self.client.post(reverse("creators:add_media", args=[self.creator.slug]), {
            "title": "Figure Study", "media_type": "embed", "sort_order": "0", "is_mature": "on",
            "embed_code": '<iframe src="https://player.vimeo.com/video/1"></iframe>',
        }, HTTP_HX_REQUEST="true")
        self.assertTrue(self.creator.media_items.get().is_mature)
        self.assertFalse(Report.objects.exists())

    def test_many_uploads_can_be_marked_at_once(self):
        url = reverse("creators:bulk_upload_media", args=[self.creator.slug])
        for extra, expected in (({"is_mature": "1"}, True), ({}, False)):
            MediaItem.objects.all().delete()
            self.client.post(url, {"files": [SimpleUploadedFile("song.mp3", b"x")], **extra})
            self.assertIs(self.creator.media_items.get().is_mature, expected)


@override_settings(ADMINS=[("Admin", "admin@example.com")])
class ReportTest(TestCase):
    def setUp(self):
        self.creator = make_creator(publish_status="published")
        self.item = make_media_item(self.creator, title="Figure Study")
        self.client.force_login(make_user())

    def report(self, **data):
        return self.client.post(reverse("report_content"), {
            "content_type": "media", "content_id": str(self.item.pk),
            "content_url": f"{self.creator.get_absolute_url()}#work-{self.item.pk}", **data,
        })

    def test_the_page_offers_it_only_for_unmarked_work(self):
        self.assertContains(self.client.get(self.creator.get_absolute_url()), 'name="should_be_mature"')
        MediaItem.objects.update(is_mature=True)
        self.assertNotContains(self.client.get(self.creator.get_absolute_url()), 'name="should_be_mature"')

    def test_the_tick_is_reason_enough_and_tells_the_admins(self):
        self.report(should_be_mature="1")
        report = Report.objects.get()
        self.assertEqual((report.content_type, report.reason), ("media", "This should be marked Mature."))
        self.assertIn(f"#work-{self.item.pk}", mail.outbox[0].body)
        self.item.refresh_from_db()
        self.assertFalse(self.item.is_mature)  # a person decides

    def test_otherwise_a_reason_is_needed(self):
        self.report()
        self.assertFalse(Report.objects.exists())

    def test_admins_can_mark_it(self):
        admin = make_user(is_staff=True, is_superuser=True)
        self.client.force_login(admin)
        self.client.post(reverse("admin:creators_mediaitem_changelist"), {
            "action": "mark_mature", "_selected_action": [str(self.item.pk)],
        })
        self.item.refresh_from_db()
        self.assertTrue(self.item.is_mature)
        self.assertTrue(self.item.mature_set_by_admin)


class AdminMarkTest(TestCase):
    """A mark an admin added can only be taken off by an admin."""

    def setUp(self):
        self.creator = make_creator(publish_status="published")
        self.item = make_media_item(self.creator, title="Figure Study")
        self.admin = make_user(is_staff=True, is_superuser=True)

    def admin_saves(self, **data):
        self.client.force_login(self.admin)
        response = self.client.post(reverse("admin:creators_mediaitem_change", args=[self.item.pk]), {
            "creator": str(self.creator.pk), "title": "Figure Study", "media_type": "audio",
            "sort_order": "0", **data,
        })
        self.assertEqual(response.status_code, 302)
        self.item.refresh_from_db()

    def creator_saves(self, **data):
        self.client.force_login(self.creator.user)
        self.client.post(
            reverse("creators:edit_media", args=[self.creator.slug, self.item.pk]),
            {"title": "New title", "media_type": "audio", "sort_order": "0", **data},
            HTTP_HX_REQUEST="true",
        )
        self.item.refresh_from_db()
        self.assertEqual(self.item.title, "New title")

    def test_the_creator_cannot_remove_it(self):
        self.admin_saves(is_mature="on")
        self.creator_saves()
        self.assertTrue(self.item.is_mature)
        form = self.client.get(reverse("creators:edit_media", args=[self.creator.slug, self.item.pk]))
        self.assertContains(form, "only an admin can change it")

    def test_an_admin_can_give_the_choice_back(self):
        self.admin_saves(is_mature="on")
        self.admin_saves()
        self.assertFalse(self.item.mature_set_by_admin)
        self.creator_saves(is_mature="on")
        self.creator_saves()
        self.assertFalse(self.item.is_mature)

    def test_an_admin_fixing_something_else_does_not_take_over_the_mark(self):
        self.creator_saves(is_mature="on")
        self.admin_saves(is_mature="on", description="Fixed a typo")
        self.assertFalse(self.item.mature_set_by_admin)
        self.creator_saves()
        self.assertFalse(self.item.is_mature)

    def test_it_also_works_from_the_profile_in_the_admin(self):
        from apps.creators.admin import MediaItemInline
        from django.forms import modelform_factory

        form_class = modelform_factory(type(self.item), form=MediaItemInline.form, fields=["is_mature"])
        form = form_class({"is_mature": "on"}, instance=self.item)
        self.assertTrue(form.is_valid())
        form.save()
        self.item.refresh_from_db()
        self.assertTrue(self.item.mature_set_by_admin)
