"""The browser's upload warning has to match what the web server accepts."""

import re
from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase


class UploadLimitTest(SimpleTestCase):
    def find(self, path, pattern):
        return re.findall(pattern, (Path(settings.BASE_DIR) / path).read_text())

    def test_the_limit_is_the_same_everywhere(self):
        limit = self.find("static/js/upload-limit.js", r"LIMIT_MB = (\d+);")
        self.assertEqual(len(limit), 1)
        for path in ("docker/nginx.conf", "docker/nginx.prod.conf"):
            self.assertEqual(self.find(path, r"client_max_body_size (\d+)M;"), limit, path)
        for name in ("_media_form", "add_media", "_media_items"):
            self.assertEqual(self.find(f"templates/creators/{name}.html", r"up to (\d+) MB"), limit, name)
