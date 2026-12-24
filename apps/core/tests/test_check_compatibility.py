"""The weekly dependency check: scripts/check_compatibility.py."""

import importlib.util

from django.conf import settings
from django.test import SimpleTestCase

spec = importlib.util.spec_from_file_location(
    "check_compatibility", settings.BASE_DIR / "scripts" / "check_compatibility.py")
check = importlib.util.module_from_spec(spec)
spec.loader.exec_module(check)


def result(which, passed=True, details=()):
    return {"set": which, "changes": [["django", "5.2.20", "6.1.4"]], "deprecations": [],
            "checks": [{"name": "Test suite", "passed": passed, "details": list(details)}]}


class CompatibilityCheckTest(SimpleTestCase):
    def render(self, results):
        return check.render(results, "https://example.com/run", "2026-12-23")

    def test_lifts_only_the_named_caps(self):
        # Not the real requirements.in: the check runs this test after editing it.
        text = "# Django 5\nDjango>=5.2,<5.3\nwagtail>=7.4,<7.5\ndjango-axes>=8,<9\nsentry-sdk>=3.1,<4\n"
        self.assertEqual(
            check.lift_caps(text),
            "# Django 5\nDjango>=5.2\nwagtail>=7.4\ndjango-axes>=8,<9\nsentry-sdk>=3.1,<4\n")

    def test_lists_version_differences(self):
        self.assertEqual(
            check.changes({"a": "1", "b": "1", "c": "1"}, {"a": "1", "b": "2", "d": "1"}),
            [("b", "1", "2"), ("c", "1", None), ("d", None, "1")])

    def test_finds_failures_and_our_own_deprecations(self):
        output = ("FAIL: test_a (apps.x.T.test_a)\nERROR: test_b (apps.x.T.test_b)\n"
                  "/tmp/hub/apps/x/views.py:3: RemovedInDjango70Warning: old\n"
                  "/tmp/venv/lib/other/apps/y.py:9: DeprecationWarning: not ours\n")
        self.assertEqual(len(check.failures(output)), 2)
        self.assertEqual(check.deprecations(output, "/tmp/hub"),
                         ["apps/x/views.py:3 RemovedInDjango70Warning: old"])

    def test_a_crash_without_test_names_shows_the_error_not_the_cleanup(self):
        output = "\n".join(["starting", "web-1    | SystemCheckError: bad", "why"]
                           + ["Container removed"] * 40)
        self.assertEqual(check.failures(output)[:2],
                         ["web-1    | SystemCheckError: bad", "why"])
        self.assertEqual(check.failures("one\ntwo\n"), ["one", "two"])

    def test_a_missing_result_is_not_reported_as_a_pass(self):
        body, state = self.render({"allowed": result("allowed")})
        self.assertEqual(state, {"allowed": "passed", "next": "did not finish"})
        self.assertIn("Did not finish", body)

    def test_output_cannot_leave_its_code_block(self):
        body, _ = self.render({"next": result("next", False, ["FAIL: ``` @someone"])})
        self.assertIn("```text\nFAIL: ''' @someone\n```", body)

    def test_comments_only_when_a_result_changes(self):
        good = {"allowed": result("allowed"), "next": result("next")}
        body, state = self.render(good)
        self.assertEqual(check.changed(body, state), [])
        _, worse = self.render({**good, "next": result("next", False)})
        self.assertEqual(check.changed(body, worse), [
            "- Newest versions with the Django and Wagtail caps lifted: "
            "passed → failed: Test suite"])
