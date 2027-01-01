"""One person's input, or a mail outage, shouldn't take the site down."""

import io
import smtplib
import time
from unittest import mock

from allauth.account.models import EmailAddress
from django import forms
from django.contrib.auth import get_user_model
from django.contrib.messages import get_messages
from django.core import mail
from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.template.loader import get_template
from django.test import SimpleTestCase, TestCase, override_settings
from django.urls import reverse
from PIL import Image

from apps.core.image_utils import MAX_MEDIA_SIZE, optimize_image
from apps.core.models import Report
from apps.core.rich_text import MAX_TEXT, clean_html, editable
from apps.creators.models import MediaItem
from apps.creators.tests.helpers import make_creator, make_user
from apps.core.tests.test_image_utils import FakeImageField
from apps.events.forms import BookingRequestForm

NESTED = "<ul><li>" * 8000


def picture(width, height, format="PNG", **options):
    buffer = io.BytesIO()
    Image.new("1" if format == "PNG" else "RGB", (width, height)).save(buffer, format, **options)
    return buffer.getvalue()


class LongTextTest(SimpleTestCase):
    def test_too_much_text_or_formatting_is_refused(self):
        for text in ("a" * (MAX_TEXT + 1), "<b>" * 1001, NESTED):
            with self.assertRaises(forms.ValidationError):
                clean_html(text)
        self.assertEqual(clean_html("<p>Rock</p>" * 400), "<p>Rock</p>" * 400)

    def test_refused_text_is_shown_again_quickly(self):
        start = time.monotonic()
        for text in (NESTED, NESTED.replace("<", "&lt;")[:MAX_TEXT]):
            self.assertEqual(editable(text), text)
        self.assertLess(time.monotonic() - start, 2)


class LongPlainTextTest(TestCase):
    def test_plain_text_has_a_limit_too(self):
        form = BookingRequestForm({"preferred_dates": "May", "message": "a" * (MAX_TEXT + 1)})
        self.assertFalse(form.is_valid())
        self.assertIn("too long", str(form.errors["message"]))

    def test_long_report_is_refused(self):
        self.client.force_login(make_user())
        self.client.post(reverse("report_content"), {
            "content_type": "event", "content_id": "x", "reason": "a" * 5001,
        })
        self.assertFalse(Report.objects.exists())


class HugePictureTest(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.creator = make_creator()
        cls.huge = picture(9000, 9000)

    def setUp(self):
        self.client.force_login(self.creator.user)

    def upload(self):
        return SimpleUploadedFile("huge.png", self.huge, "image/png")

    def test_image_fields_say_it_may_be_too_large(self):
        with self.assertRaisesMessage(forms.ValidationError, "64 megapixels"):
            forms.ImageField().clean(self.upload())

    def test_media_form_refuses_it(self):
        response = self.client.post(reverse("creators:add_media"), {
            "title": "Huge", "media_type": "image", "sort_order": 0, "file": self.upload(),
        })
        self.assertContains(response, "64 megapixels")
        self.assertFalse(MediaItem.objects.exists())

    def test_uploading_several_skips_only_the_huge_one(self):
        small = SimpleUploadedFile("small.png", picture(20, 20), "image/png")
        response = self.client.post(
            reverse("creators:bulk_upload_media"), {"files": [self.upload(), small]},
            headers={"hx-request": "true"},
        )
        self.assertContains(response, "huge.png")
        self.assertEqual([i.title for i in MediaItem.objects.all()], ["Small"])


class LargePhotoTest(SimpleTestCase):
    def test_sideways_photo_is_turned_and_shrunk(self):
        exif = Image.Exif()
        exif[0x0112] = 6
        field = FakeImageField(picture(4000, 3000, "JPEG", exif=exif), "photo.jpg")
        self.assertTrue(optimize_image(field, MAX_MEDIA_SIZE))
        # Turned upright it is 3000 x 4000, so the height is what limits it.
        self.assertEqual(Image.open(io.BytesIO(field.saved_content)).size, (810, 1080))

    def test_large_jpeg_is_read_at_a_smaller_size(self):
        field = FakeImageField(picture(6000, 4000, "JPEG"), "photo.jpg")
        loaded = []
        real = Image.Image.resize

        def resize(img, *args, **kwargs):
            loaded.append(img.size[0])
            return real(img, *args, **kwargs)

        with mock.patch.object(Image.Image, "resize", resize):
            optimize_image(field, (800, 800))
        self.assertLess(max(loaded), 6000)


@override_settings(ACCOUNT_RATE_LIMITS={"confirm_email": "1/3m/key"})
class MailOutageTest(TestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)

    def outage(self, error=smtplib.SMTPServerDisconnected("down for pat@example.com")):
        return mock.patch("django.core.mail.EmailMessage.send", side_effect=error)

    def told(self, response):
        return [str(m) for m in get_messages(response.wsgi_request)]

    def test_signing_up_works_and_signing_in_sends_the_link(self):
        with self.outage(), self.assertLogs("apps.core.adapters", "ERROR") as logs:
            response = self.client.post(reverse("account_signup"), {
                "username": "pat", "email": "Pat@example.com",
                "password1": "Outage-pass-1", "password2": "Outage-pass-1",
            })
        self.assertEqual(response.status_code, 302)
        self.assertNotIn("pat@example.com", " ".join(logs.output))
        told = self.told(response)
        self.assertEqual(len(told), 1, told)
        self.assertIn("couldn't send", told[0])
        self.assertTrue(get_user_model().objects.filter(username="pat").exists())

        self.client.post(reverse("account_login"), {"login": "pat", "password": "Outage-pass-1"})
        self.assertEqual([m.to for m in mail.outbox], [["pat@example.com"]])

    def test_password_reset_says_so(self):
        user = make_user(email="sam@example.com")
        EmailAddress.objects.get_or_create(user=user, email=user.email, defaults={"verified": True, "primary": True})
        with self.outage(TimeoutError()), self.assertLogs("apps.core.adapters", "ERROR"):
            response = self.client.post(reverse("account_reset_password"), {"email": "sam@example.com"})
        self.assertEqual(response.status_code, 302)
        self.assertIn("couldn't send", self.told(response)[0])


class AddressSearchTest(TestCase):
    def test_results_are_never_treated_as_html(self):
        page = get_template("admin/core/address/change_form.html").template.source
        self.assertNotIn("li.innerHTML", page)


class BackButtonTest(TestCase):
    def test_going_back_reloads_instead_of_restoring_a_copy(self):
        self.assertContains(self.client.get(reverse("creators:directory")), '"refreshOnHistoryMiss": true')
