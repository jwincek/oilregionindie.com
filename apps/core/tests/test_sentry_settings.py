"""
Sentry is configured only when SENTRY_DSN is set, which it isn't in tests
or CI, so an incompatible sdk version would first show up in production.
"""

import os
import subprocess
import sys

from django.conf import settings
from django.test import SimpleTestCase


class SentrySettingsTest(SimpleTestCase):
    def test_settings_load_with_sentry_on(self):
        code = (
            "import django; django.setup(); import sentry_sdk; "
            "print(sentry_sdk.get_client().options['send_default_pii'])"
        )
        result = subprocess.run(
            [sys.executable, "-c", code],
            cwd=settings.BASE_DIR, capture_output=True, text=True, timeout=60,
            env={
                **os.environ,
                "DJANGO_SETTINGS_MODULE": "config.settings",
                # Nothing listens here, so no report can leave the machine.
                "SENTRY_DSN": "http://key@127.0.0.1:9/1",
            },
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip().splitlines()[-1], "False")
