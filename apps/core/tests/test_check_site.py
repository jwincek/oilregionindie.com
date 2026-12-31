"""scripts/check_site.py must notice a broken site, and not guess."""

import argparse
import importlib.util
import ssl
from unittest import mock

from django.conf import settings
from django.test import SimpleTestCase

_spec = importlib.util.spec_from_file_location(
    "check_site", settings.BASE_DIR / "scripts" / "check_site.py")
check_site = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(check_site)

BASE = "https://hub.test"
HSTS = ("Strict-Transport-Security", "max-age=3600")


class FakeSite:
    """A correctly deployed site. Tests break one thing at a time."""

    base, host, https, login = BASE, "hub.test", True, None

    def __init__(self):
        page = ('<link href="/static/site.css">'
                f'<meta property="og:image" content="{BASE}/static/og.png">')
        self.pages = {p: (200, [HSTS], page) for p in check_site.PAGES}
        self.pages["/accounts/login/"] = (200, [("Set-Cookie", "csrftoken=x; Secure")], "")
        self.pages["/terms/"] = self.pages["/privacy/"] = (200, [], "Run by Ann Example")
        self.pages["/static/site.css"] = self.pages["/static/og.png"] = (200, [], "")
        self.pages[check_site.PUBLIC_FILE] = (200, [], "test")
        self.pages["http://hub.test/"] = (301, [("Location", BASE + "/")], "")
        self.days, self.open_ports, self.asks_for_password = 60, set(), False

    def fetch(self, url, use_login=True):
        if self.asks_for_password and not (self.login and use_login):
            return check_site.Response(401)
        status, headers, body = self.pages.get(url, (404, [], "Not found"))
        return check_site.Response(status, headers, body.encode())

    def certificate_days(self):
        if isinstance(self.days, Exception):
            raise self.days
        return self.days

    def port_open(self, port):
        return port in self.open_ports


class CheckSiteTest(SimpleTestCase):
    def setUp(self):
        self.site = FakeSite()

    def problems(self):
        return {name: status for status, name, _ in check_site.run(self.site)
                if status != check_site.PASS}

    def test_healthy_site_passes_everything(self):
        self.assertEqual(self.problems(), {})
        self.assertEqual(len(check_site.run(self.site)), 13)

    def test_broken_page(self):
        self.site.pages["/map/"] = (500, [], "")
        self.assertEqual(self.problems(), {"Pages load": "FAIL"})

    def test_policies_with_blanks_or_missing(self):
        for page in ((200, [], "Run by [FILL IN: name]"), (404, [], "")):
            with self.subTest(page=page):
                self.site.pages["/privacy/"] = page
                self.assertEqual(
                    self.problems(), {"Terms and Privacy Policy are filled in": "WARN"})

    def test_shared_password(self):
        self.site.asks_for_password = True
        self.assertEqual(self.problems(), {"Shared password": "FAIL"})
        self.site.login = ("testers", "secret")
        self.assertEqual(self.problems(), {})
        self.site.asks_for_password = False
        self.assertEqual(self.problems(), {"Shared password is required": "FAIL"})

    def test_password_is_sent_only_to_the_site_over_https(self):
        site = check_site.Site(BASE, ("testers", "secret"))
        for url, sent in (
            ("/", True), (BASE + "/x", True), ("http://hub.test/", False),
            ("https://cdn.example/a.css", False), (BASE + ".evil.example/", False),
        ):
            with self.subTest(url=url), mock.patch.object(site, "_opener") as opener:
                site.fetch(url)
                self.assertEqual(opener.open.call_args[0][0].has_header("Authorization"), sent)

    def test_hidden_from_search_engines(self):
        status, headers, page = self.site.pages["/"]
        self.site.pages["/"] = (status, [*headers, ("X-Robots-Tag", "noindex, nofollow")], page)
        self.assertEqual(self.problems(), {"Search engines may list the site": "WARN"})

    def test_missing_static_file(self):
        del self.site.pages["/static/site.css"]
        self.assertEqual(self.problems(), {"Styles, scripts, and icons load": "FAIL"})

    def test_insecure_cookie_and_missing_hsts(self):
        self.site.pages["/accounts/login/"] = (200, [("Set-Cookie", "csrftoken=x")], "")
        self.site.pages["/"] = (200, [], '<link href="/static/site.css">')
        self.assertEqual(self.problems(), {
            "Cookies are HTTPS-only": "FAIL", "Browsers are told to use HTTPS": "FAIL"})

    def test_no_redirect_to_https(self):
        self.site.pages["http://hub.test/"] = (200, [], "")
        self.assertEqual(self.problems(), {"HTTP redirects to HTTPS": "FAIL"})

    def test_debug_mode(self):
        self.site.pages["/check-site-missing-page/"] = (404, [], "you have DEBUG = True in")
        self.assertEqual(self.problems(), {"Debug mode is off": "FAIL"})

    def test_links_to_localhost(self):
        self.site.pages["/events/"] = (
            200, [], '<meta property="og:image" content="http://localhost:8000/static/og.png">')
        self.assertEqual(self.problems(), {"Links use the public address": "FAIL"})

    def test_public_address_is_unknown_without_the_link(self):
        self.site.pages["/events/"] = (200, [], "")
        self.assertEqual(self.problems(), {"Links use the public address": "SKIP"})

    def test_exposed_paid_file(self):
        self.site.pages[check_site.PAID_FILE] = (200, [], "test")
        self.assertEqual(self.problems(), {"Paid files are blocked": "FAIL"})

    def test_paid_files_are_not_called_blocked_without_test_files(self):
        del self.site.pages[check_site.PUBLIC_FILE]
        self.assertEqual(self.problems(), {"Paid files are blocked": "SKIP"})

    def test_open_ports(self):
        self.site.open_ports = {5432, 8080}
        self.assertEqual(self.problems(), {
            "Database and Redis are private": "FAIL", "No other ports are open": "WARN"})

    def test_certificate(self):
        self.site.days = 5
        self.assertEqual(self.problems(), {"HTTPS certificate": "WARN"})
        error = ssl.SSLCertVerificationError(1, "bad")
        error.verify_message = "self-signed certificate"
        self.site.days = error
        self.assertEqual(self.problems(), {"HTTPS certificate": "FAIL"})

    def test_site_that_does_not_answer(self):
        def refuse(url):
            raise ConnectionRefusedError("refused")
        self.site.fetch = refuse
        self.assertIn("FAIL", self.problems().values())

    def test_address(self):
        self.assertEqual(check_site.site_address("hub.test/"), BASE)
        self.assertEqual(check_site.site_address("http://localhost:8000"), "http://localhost:8000")
        for bad in ("http://hub.test", "https://hub.test/events/", ""):
            with self.subTest(bad), self.assertRaises(argparse.ArgumentTypeError):
                check_site.site_address(bad)
