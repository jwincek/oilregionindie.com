"""Uploaded files and addresses are erased when nothing uses them any more."""

import shutil
import tempfile
from unittest import mock

from django.core.files.base import ContentFile
from django.core.files.storage import default_storage
from django.db import transaction
from django.test import TestCase, override_settings
from django.urls import reverse

from apps.commerce.tests.helpers import make_product
from apps.core import leftovers
from apps.core.models import Address
from apps.creators.models import MediaItem
from apps.creators.tests.helpers import make_creator, make_user
from apps.events.models import Event
from apps.events.tests.helpers import make_event
from apps.venues.tests.helpers import make_venue

MEDIA = tempfile.mkdtemp()


def upload(name="a.gif"):
    return ContentFile(b"not really an image", name=name)


@override_settings(MEDIA_ROOT=MEDIA)
class LeftoversTest(TestCase):
    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(MEDIA, ignore_errors=True)

    def committed(self):
        return self.captureOnCommitCallbacks(execute=True)

    def assertStored(self, name, stored):
        self.assertEqual(default_storage.exists(name), stored, name)

    def test_every_kind_of_upload_and_address_is_covered(self):
        fields = {
            f"{model.__name__}.{field.name}"
            for model, tracked in leftovers._tracked_fields().items() for field in tracked
        }
        self.assertEqual(fields, {
            "FeaturedItem.image",
            "UserProfile.avatar", "UserProfile.address",
            "CreatorProfile.profile_image", "CreatorProfile.header_image", "CreatorProfile.address",
            "VenueProfile.profile_image", "VenueProfile.header_image", "VenueProfile.address",
            "MediaItem.file", "MediaItem.thumbnail", "EventSeries.poster_image",
            "Event.poster_image", "Event.location_address",
            "Product.file", "ProductImage.image", "ProductGroup.image",
        })

    def test_deleting_an_account_erases_its_files_and_addresses(self):
        user = make_user()
        home, hall = (Address.objects.create(street=s, city="Oil City", state="PA") for s in "ab")
        creator = make_creator(user=user, address=home, profile_image=upload(), header_image=upload())
        media = MediaItem.objects.create(
            creator=creator, title="Me", media_type="image", file=upload())
        event = make_event(created_by=user, poster_image=upload(), location_address=hall)
        product = make_product(creator=creator, file=upload("song.mp3"))
        names = [creator.profile_image.name, creator.header_image.name, media.file.name,
                 event.poster_image.name, product.file.name]
        for name in names:
            self.assertStored(name, True)

        self.client.force_login(user)
        with self.committed():
            self.client.post(reverse("delete_account"), {"confirm": "DELETE"})
        for name in names:
            self.assertStored(name, False)
        self.assertFalse(Address.objects.exists())

    def test_replacing_or_clearing_an_image_erases_the_old_one(self):
        creator = make_creator(profile_image=upload())
        first = creator.profile_image.name
        with self.committed():
            creator.profile_image = upload()
            creator.save()
        second = creator.profile_image.name
        self.assertStored(first, False)
        self.assertStored(second, True)
        with self.committed():
            creator.profile_image = ""
            creator.save()
        self.assertStored(second, False)

    def test_other_changes_keep_the_files_and_address(self):
        address = Address.objects.create(city="Oil City", state="PA")
        venue = make_venue(profile_image=upload(), address=address)
        with self.committed():
            venue.name = "New name"
            venue.save()
            venue.save(update_fields=["name"])
        self.assertStored(venue.profile_image.name, True)
        self.assertTrue(Address.objects.filter(pk=address.pk).exists())

    def test_a_shared_poster_and_address_last_until_nobody_uses_them(self):
        address = Address.objects.create(city="Oil City", state="PA")
        event = make_event(poster_image=upload(), location_address=address)
        copy = make_event(poster_image=event.poster_image.name, location_address=address)
        name = event.poster_image.name
        with self.committed():
            event.delete()
        self.assertStored(name, True)
        self.assertTrue(Address.objects.exists())
        with self.committed():
            Event.objects.filter(pk=copy.pk).delete()
        self.assertStored(name, False)
        self.assertFalse(Address.objects.exists())

    def test_two_rows_sharing_a_file_deleted_together(self):
        event = make_event(poster_image=upload())
        make_event(poster_image=event.poster_image.name)
        with self.committed():
            Event.objects.all().delete()
        self.assertStored(event.poster_image.name, False)

    def test_an_address_that_was_never_used_is_left_alone(self):
        spare = Address.objects.create(city="Titusville", state="PA")
        used = Address.objects.create(city="Oil City", state="PA")
        venue = make_venue(address=used)
        with self.committed():
            venue.address = None
            venue.save()
        self.assertEqual(list(Address.objects.all()), [spare])

    def test_nothing_is_erased_if_the_change_is_undone(self):
        creator = make_creator(profile_image=upload())
        with self.committed():
            with self.assertRaises(ZeroDivisionError), transaction.atomic():
                creator.delete()
                1 / 0
        self.assertStored(creator.profile_image.name, True)

    def test_a_storage_failure_is_logged_and_does_not_stop_the_page(self):
        creator = make_creator(profile_image=upload())
        with mock.patch.object(type(default_storage._wrapped), "delete", side_effect=OSError), \
                self.assertLogs("django", "ERROR"), self.committed():
            creator.delete()
