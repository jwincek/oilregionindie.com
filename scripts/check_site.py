#!/usr/bin/env python3
"""
Check a deployed hub from the outside.

    python3 scripts/check_site.py hub.example.com

If the site has a shared password, add the name for it, such as --login testers,
and type the password when asked.

Run it from your own computer, not the server, so it sees what visitors see.
It needs only Python 3.9 or later, only reads pages, and changes nothing.
It exits with 1 if anything failed.

SKIP means it could not tell, not that the check passed.
"""

import argparse
import base64
import getpass
import re
import socket
import ssl
import sys
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urljoin, urlsplit

PASS, FAIL, WARN, SKIP = "PASS", "FAIL", "WARN", "SKIP"

PAGES = ["/", "/creators/", "/venues/", "/events/", "/map/", "/search/?q=music",
         "/accounts/login/", "/accounts/signup/", "/cms/login/", "/sitemap.xml"]
PUBLIC_FILE = "/media/check-site.txt"
PAID_FILE = "/media/commerce/downloads/check-site.txt"

PLANT = """In the web container, run:
         mkdir -p media/commerce/downloads
         echo test | tee media/check-site.txt > media/commerce/downloads/check-site.txt
       Run this script again, then delete both files."""

BY_HAND = [
    "A sign-up email arrives, isn't in spam, and its link works.",
    "An uploaded image displays.",
    "A backup restores, and copies are kept off the server.",
    "Something outside the server alerts you when the site is down.",
]


class Response:
    def __init__(self, status, headers=None, body=b""):
        self.status = status
        self.headers = [(k.lower(), v) for k, v in (headers or [])]
        self.text = body.decode("utf-8", "replace")

    def header(self, name):
        return next((v for k, v in self.headers if k == name), "")


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


class Site:
    def __init__(self, base, login=None):
        self.base = base
        self.login = login  # (name, password) that the proxy asks for
        parts = urlsplit(base)
        self.host, self.https = parts.hostname, parts.scheme == "https"
        self.port = parts.port or (443 if self.https else 80)
        self._opener = urllib.request.build_opener(_NoRedirect)

    def fetch(self, url, use_login=True):
        """GET one URL without following redirects."""
        url = urljoin(self.base + "/", url)
        headers = {"User-Agent": "check-site"}
        # Never over plain HTTP, or to another site that a page links to.
        if self.login and use_login and url.startswith(self.base + "/"):
            pair = ":".join(self.login).encode()
            headers["Authorization"] = "Basic " + base64.b64encode(pair).decode()
        request = urllib.request.Request(url, headers=headers)
        try:
            with self._opener.open(request, timeout=20) as r:
                return Response(r.status, r.headers.items(), r.read(2_000_000))
        except urllib.error.HTTPError as e:
            return Response(e.code, e.headers.items(), e.read(200_000))

    def certificate_days(self):
        with socket.create_connection((self.host, self.port), timeout=15) as raw:
            context = ssl.create_default_context()
            with context.wrap_socket(raw, server_hostname=self.host) as tls:
                expires = ssl.cert_time_to_seconds(tls.getpeercert()["notAfter"])
        return int((expires - time.time()) // 86400)

    def port_open(self, port):
        try:
            socket.create_connection((self.host, port), timeout=4).close()
            return True
        except OSError:
            return False


def check_certificate(site):
    try:
        days = site.certificate_days()
    except ssl.SSLCertVerificationError as e:
        hint = ""
        if "local issuer" in str(e):
            hint = (" If browsers accept the site, this computer's Python may be"
                    " missing its root certificates.")
        yield FAIL, "HTTPS certificate", f"{e.verify_message}.{hint}"
        return
    except OSError as e:
        yield FAIL, "HTTPS certificate", f"could not connect: {e}"
        return
    # Caddy and Coolify renew well before this.
    yield (WARN if days < 14 else PASS), "HTTPS certificate", f"valid for {days} more days"


def check_http_redirect(site):
    try:
        r = site.fetch(f"http://{site.host}/")
    except OSError as e:
        yield WARN, "HTTP redirects to HTTPS", f"nothing answers on port 80: {e}"
        return
    ok = r.status in (301, 302, 307, 308) and r.header("location").startswith("https://")
    yield (PASS if ok else FAIL), "HTTP redirects to HTTPS", f"status {r.status}"


def check_pages(site):
    with ThreadPoolExecutor(4) as pool:
        responses = list(pool.map(site.fetch, PAGES))
    bad = [f"{p} -> {r.status}" for p, r in zip(PAGES, responses) if r.status != 200]
    yield (FAIL if bad else PASS), "Pages load", ", ".join(bad) or f"{len(PAGES)} pages"
    by_path = dict(zip(PAGES, responses))

    found = set()
    for path in ("/", "/map/"):
        links = re.findall(r'(?:src|href|content)="([^"]*/static/[^"]+)"', by_path[path].text)
        found.update(urlsplit(link).path for link in links)
    static = sorted(found)[:15]
    if not static:
        yield SKIP, "Styles, scripts, and icons load", "no static files found on the home or map page"
    else:
        with ThreadPoolExecutor(4) as pool:
            results = list(pool.map(site.fetch, static))
        bad = [f"{u} -> {r.status}" for u, r in zip(static, results) if r.status != 200]
        yield (FAIL if bad else PASS), "Styles, scripts, and icons load", \
            ", ".join(bad) or f"{len(static)} files"

    if site.https:
        login = by_path["/accounts/login/"]
        cookies = [v for k, v in login.headers if k == "set-cookie"]
        if not cookies:
            yield SKIP, "Cookies are HTTPS-only", "the sign-in page set no cookies"
        else:
            bad = [c.split("=")[0] for c in cookies if "secure" not in c.lower()]
            yield (FAIL if bad else PASS), "Cookies are HTTPS-only", ", ".join(bad)
        hsts = by_path["/"].header("strict-transport-security")
        yield (PASS if hsts else FAIL), "Browsers are told to use HTTPS", hsts or \
            "no Strict-Transport-Security header"


def check_password(site):
    if not site.login:
        return
    name = "Shared password is required"
    paths = ["/", "/accounts/signup/", "/static/", "/media/"]
    is_open = [p for p in paths if site.fetch(p, use_login=False).status != 401]
    yield (FAIL if is_open else PASS), name, \
        ", ".join(is_open) + " opens without it" if is_open else ""


def check_search_engines(site):
    name = "Search engines may list the site"
    if "noindex" in site.fetch("/").header("x-robots-tag"):
        yield WARN, name, "they are asked not to. At launch, set HIDE_FROM_SEARCH=False"
    else:
        yield PASS, name, ""


def check_debug(site):
    r = site.fetch("/check-site-missing-page/")
    if "DEBUG = True" in r.text or "djdt" in r.text:
        yield FAIL, "Debug mode is off", "set DJANGO_DEBUG=False: error pages reveal settings"
    elif r.status != 404:
        yield FAIL, "Debug mode is off", f"a missing page returned {r.status}, not 404"
    else:
        yield PASS, "Debug mode is off", ""


def check_public_address(site):
    """Every page's sharing image is linked through WAGTAILADMIN_BASE_URL."""
    name = "Links use the public address"
    match = re.search(r'property="og:image" content="([^"]*)"', site.fetch("/events/").text)
    if not match:
        yield SKIP, name, "no sharing image link found. Check the web log for W011"
    elif match[1].startswith(site.base + "/"):
        yield PASS, name, ""
    else:
        yield FAIL, name, (f"found {match[1]}. Set WAGTAILADMIN_BASE_URL={site.base}, "
                           "or links in emails won't work")


def check_policies(site):
    """The starter Terms and Privacy Policy have blanks for the hub's owner."""
    name = "Terms and Privacy Policy are filled in"
    pages = {path: site.fetch(path) for path in ("/terms/", "/privacy/")}
    blank = [p for p, r in pages.items() if "[FILL IN" in r.text]
    missing = [f"{p} -> {r.status}" for p, r in pages.items() if r.status != 200]
    if blank:
        yield WARN, name, f"look for [FILL IN on {' and '.join(blank)}, and edit it at /cms/"
    elif missing:
        yield WARN, name, ", ".join(missing)
    else:
        yield PASS, name, ""


def check_paid_files(site):
    name = "Paid files are blocked"
    paid = site.fetch(PAID_FILE)
    if paid.status == 200:
        yield FAIL, name, f"{PAID_FILE} can be downloaded. Restart nginx, then check its config"
    elif site.fetch(PUBLIC_FILE).status != 200:
        # A blocked file and a missing one look the same from outside.
        yield SKIP, name, "no test files on the server. " + PLANT
    elif paid.status in (403, 404):
        yield PASS, name, "now delete both test files"
    else:
        yield FAIL, name, f"unexpected status {paid.status}"


def check_ports(site):
    private = {5432: "PostgreSQL", 6379: "Redis"}
    direct = {8000: "the app, or Coolify's setup page", 8080: "nginx without HTTPS"}
    ports = [*private, *direct]
    with ThreadPoolExecutor(4) as pool:
        is_open = dict(zip(ports, pool.map(site.port_open, ports)))
    bad = [f"{p} ({private[p]})" for p in private if is_open[p]]
    yield (FAIL if bad else PASS), "Database and Redis are private", ", ".join(bad)
    odd = [f"{p} ({direct[p]})" for p in direct if is_open[p]]
    yield (WARN if odd else PASS), "No other ports are open", \
        ", ".join(odd) + " answers from the internet" if odd else "checked 8000 and 8080"


def run(site, ports=True):
    checks = [check_password, check_pages, check_search_engines, check_debug, check_public_address, check_policies, check_paid_files]
    if site.https:
        checks = [check_certificate, check_http_redirect, *checks]
        if ports:
            checks.append(check_ports)
    try:
        refused = site.fetch("/").status == 401
    except OSError:
        refused = False  # the checks below say why
    if refused:
        return [(FAIL, "Shared password", "the site refused the name or password" if site.login
                 else "the site asks for one. Add --login and its name, such as --login testers")]
    results = []
    for check in checks:
        try:
            for result in check(site):
                results.append(result)
        except OSError as e:  # includes URLError and timeouts
            title = check.__name__.replace("check_", "").replace("_", " ").capitalize()
            results.append((FAIL, title, f"no answer: {getattr(e, 'reason', e)}"))
    return results


def site_address(value):
    value = value.rstrip("/")
    if "://" not in value:
        value = "https://" + value
    parts = urlsplit(value)
    if not parts.hostname or parts.path or parts.query:
        raise argparse.ArgumentTypeError("give just the site's address, such as hub.example.com")
    if parts.scheme != "https" and parts.hostname not in ("localhost", "127.0.0.1"):
        raise argparse.ArgumentTypeError("the address must use https://")
    return value


def main():
    parser = argparse.ArgumentParser(description="Check a deployed hub from the outside.")
    parser.add_argument("address", type=site_address, help="such as hub.example.com")
    parser.add_argument("--no-ports", action="store_true",
                        help="don't check for open ports (use this on shared hosting)")
    parser.add_argument("--login", metavar="NAME",
                        help="the name for the site's shared password, which you're asked for")
    args = parser.parse_args()
    login = (args.login, getpass.getpass("Shared password: ")) if args.login else None

    print(f"Checking {args.address}\n")
    results = run(Site(args.address, login), ports=not args.no_ports)
    for status, name, detail in results:
        print(f"{status}  {name}" + (f": {detail}" if detail else ""))

    count = {s: sum(r[0] == s for r in results) for s in (PASS, FAIL, WARN, SKIP)}
    print(f"\n{count[PASS]} passed, {count[FAIL]} failed, "
          f"{count[WARN]} warnings, {count[SKIP]} skipped")
    print("\nStill to check by hand:")
    for item in BY_HAND:
        print(f"  - {item}")
    return 1 if count[FAIL] else 0


if __name__ == "__main__":
    sys.exit(main())
