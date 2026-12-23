"""Geocoding logs must identify an address by id, never by its text."""

import logging
from unittest.mock import Mock, patch

import httpx
from django.test import TestCase

from apps.core.geocoding import geocode_address, search_candidates
from apps.core.models import Address

LOGGER = "apps.core.geocoding"


class GeocodingLogPrivacyTest(TestCase):
    def setUp(self):
        self.address = Address.objects.create(
            street="210 Private St", city="Hiddenville", state="PA", zip_code="16301",
        )

    def assert_no_address(self, logs):
        # The formatted output includes the traceback, which is also reported.
        output = "\n".join(logs.output)
        for text in ("Private", "Hiddenville", "16301", "41.4", "-79.7"):
            self.assertNotIn(text, output)

    def test_failed_lookups(self):
        with patch("apps.core.geocoding.httpx.get", side_effect=httpx.ConnectTimeout("timed out")):
            with self.assertLogs(LOGGER, "INFO") as logs:
                self.assertFalse(geocode_address(self.address))
        self.assertEqual([r.levelname for r in logs.records], ["ERROR", "ERROR", "WARNING"])
        self.assertIn(str(self.address.pk), logs.output[-1])
        self.assert_no_address(logs)

    def test_successful_lookup(self):
        found = {"result": {"addressMatches": [{"coordinates": {"x": -79.7, "y": 41.4}}]}}
        with patch("apps.core.geocoding.httpx.get", return_value=Mock(json=lambda: found)):
            with self.assertLogs(LOGGER, "INFO") as logs:
                self.assertTrue(geocode_address(self.address))
        self.assertIn(str(self.address.pk), logs.output[0])
        self.assert_no_address(logs)

    def test_failed_search(self):
        with patch("apps.core.geocoding.httpx.get", side_effect=httpx.ConnectTimeout("timed out")):
            with self.assertLogs(LOGGER, "INFO") as logs:
                self.assertEqual(search_candidates("210 Private St, Hiddenville"), [])
        self.assertEqual(logs.records[0].levelname, "ERROR")
        self.assert_no_address(logs)

    def test_httpx_does_not_log_request_urls(self):
        # httpx logs each URL at INFO, and geocoding URLs hold the address.
        self.assertFalse(logging.getLogger("httpx").isEnabledFor(logging.INFO))
        self.assertTrue(logging.getLogger("httpx").isEnabledFor(logging.WARNING))
