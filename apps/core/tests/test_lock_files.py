"""
requirements.txt and requirements-dev.txt are generated from the .in files.
Catch an .in edit without a rebuild, and the two lock files drifting apart.
"""

import re

from django.conf import settings
from django.test import SimpleTestCase, tag
from packaging.requirements import Requirement
from packaging.utils import canonicalize_name

# The latest long-term support releases. See DEPENDENCIES.md before changing them.
LTS = {"django": "5.2", "wagtail": "7.4"}
REBUILD = "Rebuild the lock files: see Dependencies in CONTRIBUTING.md."


def wanted(filename):
    lines = (settings.BASE_DIR / filename).read_text().splitlines()
    lines = [line.split(" #")[0].strip() for line in lines]
    return [Requirement(line) for line in lines if line and line[0] not in "#-"]


def locked(filename):
    text = (settings.BASE_DIR / filename).read_text()
    pins = re.findall(r"^([A-Za-z0-9._-]+)==([^\s;\\]+)", text, re.MULTILINE)
    return {canonicalize_name(name): version for name, version in pins}


class LockFilesTest(SimpleTestCase):
    def assertSatisfied(self, source, lock):
        pins = locked(lock)
        for requirement in wanted(source):
            with self.subTest(requirement=str(requirement)):
                version = pins.get(canonicalize_name(requirement.name))
                self.assertIsNotNone(version, f"Not in {lock}. {REBUILD}")
                self.assertTrue(
                    requirement.specifier.contains(version, prereleases=True),
                    f"{lock} has {version}. {REBUILD}")

    def test_runtime_lock_matches_its_source(self):
        self.assertSatisfied("requirements.in", "requirements.txt")

    def test_dev_lock_matches_its_source(self):
        self.assertSatisfied("requirements-dev.in", "requirements-dev.txt")

    @tag("lts")
    def test_django_and_wagtail_are_long_term_support_releases(self):
        pins = locked("requirements.txt")
        for name, release in LTS.items():
            with self.subTest(name=name):
                self.assertEqual(
                    ".".join(pins[name].split(".")[:2]), release,
                    "We only run long-term support releases: see DEPENDENCIES.md.")

    def test_development_uses_the_production_versions(self):
        runtime, dev = locked("requirements.txt"), locked("requirements-dev.txt")
        self.assertEqual(
            runtime, {name: dev.get(name) for name in runtime}, REBUILD)
