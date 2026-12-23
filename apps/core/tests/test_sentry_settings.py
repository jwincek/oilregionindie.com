"""
Sentry is configured only when SENTRY_DSN is set, which it isn't in tests
or CI, so a broken or leaky configuration would first show up in production.

These start the app in a subprocess with Sentry on, make one failing request
full of personal data, and inspect what would have been sent.
"""

import json
import os
import subprocess
import sys

from django.conf import settings
from django.test import SimpleTestCase

PROBE = """
import json, logging, sys, types
import django
django.setup()
import sentry_sdk
from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.handlers.wsgi import WSGIHandler
from django.test import RequestFactory
from django.urls import path

sent = []
sentry_sdk.get_client().transport.capture_envelope = sent.append

def boom(request):
    request.user = get_user_model()(
        pk=424242, username="pii-username", email="pii-email@example.com")
    message = request.POST["message"]
    logging.getLogger("apps.probe").info("pii-infolog")
    logging.getLogger("apps.probe").error("a logged error")
    raise RuntimeError("a crash")

urls = types.ModuleType("probe_urls")
urls.urlpatterns = [path("boom/", boom)]
sys.modules["probe_urls"] = urls
settings.ROOT_URLCONF = "probe_urls"
settings.MIDDLEWARE = []
settings.ALLOWED_HOSTS = ["testserver"]

# Sentry reads the request in the WSGI handler, which test.Client skips.
factory = RequestFactory()
factory.cookies["theme"] = "pii-cookie"
request = factory.post(
    "/boom/?q=pii-query",
    {"message": "pii-message", "password": "pii-password"},
    REMOTE_ADDR="203.0.113.7",
    headers={
        "x-forwarded-for": "203.0.113.8",
        "referer": "http://testserver/?q=pii-referer",
        "user-agent": "probe-agent",
    },
)
response = WSGIHandler()(request.environ, lambda *args: None)
list(response)
response.close()
sentry_sdk.flush()
items = [
    [item.headers.get("type"), item.get_bytes().decode()]
    for envelope in sent for item in envelope.items
]
print("RESULT" + json.dumps(items))
"""


class SentrySettingsTest(SimpleTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        result = subprocess.run(
            [sys.executable, "-c", PROBE],
            cwd=settings.BASE_DIR, capture_output=True, text=True, timeout=60,
            env={
                **os.environ,
                "DJANGO_SETTINGS_MODULE": "config.settings",
                # Nothing listens here, so no report can leave the machine.
                "SENTRY_DSN": "http://key@127.0.0.1:9/1",
                "SENTRY_TRACES_SAMPLE_RATE": "1.0",
            },
        )
        lines = [x for x in result.stdout.splitlines() if x.startswith("RESULT")]
        if result.returncode or not lines:
            raise AssertionError(result.stderr)
        cls.items = json.loads(lines[-1][len("RESULT"):])

    def test_crashes_and_logged_errors_are_reported(self):
        events = [body for kind, body in self.items if kind == "event"]
        self.assertEqual(len(events), 2)
        self.assertTrue(any("a logged error" in body for body in events))
        self.assertTrue(any("a crash" in body for body in events))
        self.assertTrue(all("probe-agent" in body for body in events))

    def test_personal_data_is_not_sent(self):
        kinds = {kind for kind, _ in self.items}
        self.assertEqual(kinds, {"event", "span"})
        for kind, body in self.items:
            for value in ("pii-", "424242", "203.0.113."):
                self.assertNotIn(value, body, f"{kind} contains {value}")
