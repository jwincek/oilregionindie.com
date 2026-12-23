"""
Object storage is configured only when AWS_STORAGE_BUCKET_NAME is set, which
it isn't in tests or CI, so these start the app in a subprocess with it on.
"""

import json
import os
import subprocess
import sys
from types import SimpleNamespace

from django.conf import settings
from django.template import Context, Template
from django.test import SimpleTestCase, override_settings

PROBE = """
import json, django
django.setup()
from django.core.files.storage import default_storage as storage
from apps.commerce.models import Product
paid = Product._meta.get_field("file").storage
print("RESULT" + json.dumps({
    "upload": storage._get_write_parameters("a.jpg"),
    "overwrite": storage.file_overwrite,
    "url": storage.url("posters/a.jpg"),
    "paid_class": type(paid).__name__,
    "paid_url": paid.url("commerce/downloads/a.zip"),
    "paid_upload": getattr(paid, "_get_write_parameters", lambda name: {})("a.zip"),
}))
"""


def probe(**env):
    result = subprocess.run(
        [sys.executable, "-c", PROBE],
        cwd=settings.BASE_DIR, capture_output=True, text=True, timeout=60,
        env={
            **os.environ,
            "DJANGO_SETTINGS_MODULE": "config.settings",
            "AWS_STORAGE_BUCKET_NAME": "bucket",
            "AWS_ACCESS_KEY_ID": "id",
            "AWS_SECRET_ACCESS_KEY": "secret",
            "AWS_S3_REGION_NAME": "us-east-1",
            "AWS_S3_ENDPOINT_URL": "",
            "AWS_S3_CUSTOM_DOMAIN": "",
            "AWS_DEFAULT_ACL": "",
            "AWS_PRIVATE_BUCKET_NAME": "",
            "FEATURE_COMMERCE": "True",
            **env,
        },
    )
    lines = [x for x in result.stdout.splitlines() if x.startswith("RESULT")]
    if not lines:
        raise AssertionError(result.stderr)
    return json.loads(lines[-1][len("RESULT"):])


class StorageSettingsTest(SimpleTestCase):
    def test_plain_aws(self):
        """A blank endpoint means AWS itself, and no ACL is sent: R2 and new
        AWS buckets reject uploads that carry one."""
        found = probe()
        self.assertNotIn("ACL", found["upload"])
        self.assertIn("bucket.s3", found["url"])
        self.assertTrue(found["url"].endswith("/posters/a.jpg"))

    def test_same_named_uploads_do_not_overwrite_each_other(self):
        self.assertFalse(probe()["overwrite"])

    def test_public_address_and_acl_can_be_set(self):
        found = probe(
            AWS_S3_ENDPOINT_URL="https://account.r2.cloudflarestorage.com",
            AWS_S3_CUSTOM_DOMAIN="https://media.example.org/",
            AWS_DEFAULT_ACL="public-read",
        )
        self.assertEqual(found["url"], "https://media.example.org/posters/a.jpg")
        self.assertEqual(found["upload"]["ACL"], "public-read")

    def test_paid_files_never_go_to_the_public_bucket(self):
        self.assertEqual(probe()["paid_class"], "PaidFileSystemStorage")
        with self.assertRaisesRegex(AssertionError, "must not be the public"):
            probe(AWS_PRIVATE_BUCKET_NAME="bucket")

    def test_paid_files_in_a_private_bucket(self):
        found = probe(
            AWS_PRIVATE_BUCKET_NAME="private",
            AWS_S3_CUSTOM_DOMAIN="media.example.org",
            AWS_DEFAULT_ACL="public-read",
        )
        self.assertNotIn("ACL", found["paid_upload"])
        self.assertIn("private", found["paid_url"])
        self.assertNotIn("media.example.org", found["paid_url"])
        self.assertIn("Signature", found["paid_url"])


@override_settings(WAGTAILADMIN_BASE_URL="https://hub.example.org")
class AbsoluteImageUrlTest(SimpleTestCase):
    def render(self, url):
        template = Template("{% load seo %}{% absolute_image_url image %}")
        return template.render(Context({"image": SimpleNamespace(url=url)}))

    def test_local_images_get_the_site_address(self):
        self.assertEqual(self.render("/media/a.jpg"), "https://hub.example.org/media/a.jpg")

    def test_images_in_object_storage_keep_their_own(self):
        url = "https://media.example.org/a.jpg"
        self.assertEqual(self.render(url), url)
