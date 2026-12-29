#!/usr/bin/env python3
"""
Try the hub with newer packages than the lock files have.

    python3 scripts/check_compatibility.py run allowed   # newest our ranges allow
    python3 scripts/check_compatibility.py run next      # and lift LIFTED's caps

It works in a temporary copy with its own virtualenv, so your files, virtualenv
and database are not touched. Use Python 3.13, the version production runs.
--docker also boots the production stack from the copy.

.github/workflows/compatibility.yml runs both sets weekly and uses the "report"
command to put the results in a GitHub issue. DEPENDENCIES.md has the decisions.
"""

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# Capped to stay on long-term support releases. sentry-sdk is capped too, but
# not lifted here: passing tests can't show what personal data it would send.
LIFTED = ("django", "wagtail")

SETS = {
    "allowed": "Newest versions our ranges allow",
    "next": "Newest versions with the Django and Wagtail caps lifted",
}
TITLE = "Dependency compatibility: latest results"
LABEL = "compatibility"
STATE = re.compile(r"<!-- state: (.*?) -->")
MAX_LINES = 40


def lift_caps(text):
    """Remove the upper limit from the packages in LIFTED."""
    names = "|".join(LIFTED)
    return re.sub(rf"^({names})(\s*>=[^,\s]+),\s*<\S+", r"\1\2", text,
                  flags=re.IGNORECASE | re.MULTILINE)


def pins(text):
    return dict(re.findall(r"^([A-Za-z0-9._-]+)==([^\s;\\]+)", text, re.MULTILINE))


def changes(old, new):
    """[(name, locked version, tried version)]; None where it isn't installed."""
    return [(name, old.get(name), new.get(name))
            for name in sorted(old.keys() | new.keys())
            if old.get(name) != new.get(name)]


def failures(output):
    """The tests that failed, or if there are none, the first error, or the last lines."""
    names = re.findall(r"^((?:FAIL|ERROR): .+)$", output, re.MULTILINE)
    if names:
        return list(dict.fromkeys(names))
    lines = output.strip().splitlines()
    # Container logs put "web-1  | " in front.
    error = re.compile(r"(?:\S+\s+\| )?(?:[\w.]*(?:Error|Exception): |Expected \d+ for )")
    start = next((i for i, line in enumerate(lines) if error.match(line)), -15)
    return lines[start:][:15]


def deprecations(output, copy):
    """Our own code's use of things that a later Django or Wagtail removes."""
    found = re.findall(rf"{re.escape(str(copy))}/((?:apps|config)/\S+?:\d+): "
                       r"(\w*(?:RemovedIn|Deprecation)\w*: .+)", output)
    return sorted({f"{where} {what}" for where, what in found})


# ---- run ----

def call(command, cwd, env=None, timeout=1500):
    """Run a command; return (passed, output)."""
    print("$", " ".join(map(str, command)), flush=True)
    try:
        done = subprocess.run(command, cwd=cwd, env=env, timeout=timeout, text=True,
                              errors="replace", stdout=subprocess.PIPE,
                              stderr=subprocess.STDOUT)
    except subprocess.TimeoutExpired:
        return False, f"Stopped after {timeout} seconds."
    if done.returncode:
        print(done.stdout[-6000:], flush=True)
    return done.returncode == 0, done.stdout


def copy_project(target):
    listed = subprocess.run(
        ["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
        cwd=ROOT, check=True, capture_output=True, text=True).stdout
    for name in filter(None, listed.split("\0")):
        if (ROOT / name).is_file():
            (target / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(ROOT / name, target / name)


def run(which, docker=False):
    result = {"set": which, "checks": [], "changes": [], "deprecations": []}

    def record(name, passed, details=()):
        result["checks"].append(
            {"name": name, "passed": passed, "details": [] if passed else list(details)})
        return passed

    with tempfile.TemporaryDirectory() as temp:
        temp = Path(temp).resolve()
        copy, venv, tools = temp / "hub", temp / "venv", temp / "tools"
        copy.mkdir()
        copy_project(copy)
        locked = pins((copy / "requirements-dev.txt").read_text())
        if which == "next":
            source = copy / "requirements.in"
            before = source.read_text()
            if lift_caps(before) == before:
                sys.exit("Found no caps to lift in requirements.in. Update LIFTED or lift_caps().")
            source.write_text(lift_caps(before))

        for path in (venv, tools):
            subprocess.run([sys.executable, "-m", "venv", path], check=True)
        subprocess.run([tools / "bin/pip", "install", "-q", "pip-tools"], check=True)
        for name in ("requirements.in", "requirements-dev.in"):
            passed, output = call([tools / "bin/pip-compile", "--upgrade", "--quiet",
                                   "--strip-extras", "--allow-unsafe", name], copy)
            if not passed:
                record("Versions that work together", False, failures(output))
                return result
        record("Versions that work together", True)
        result["changes"] = changes(locked, pins((copy / "requirements-dev.txt").read_text()))

        passed, output = call([venv / "bin/pip", "install", "-q", "-r",
                               "requirements-dev.txt"], copy)
        if not record("Install", passed, failures(output)):
            return result

        env = {
            **os.environ,
            "PATH": f"{venv / 'bin'}{os.pathsep}{os.environ['PATH']}",
            "DJANGO_SECRET_KEY": "compatibility-check-only",
            "DJANGO_DEBUG": "True",
            "DATABASE_URL": os.environ.get("DATABASE_URL", f"sqlite:///{temp / 'db.sqlite3'}"),
        }
        python = venv / "bin/python"
        passed, output = call([python, "manage.py", "makemigrations", "--check", "--dry-run"],
                              copy, env)
        record("No new migrations needed", passed, failures(output))
        passed, output = call(
            # The "lts" test only says that we don't ship these versions.
            [python, "manage.py", "test", "--parallel", "auto", "--exclude-tag", "lts"], copy,
            {**env, "PYTHONWARNINGS": "default"})
        record("Test suite", passed, failures(output))
        ran = re.search(r"^Ran (\d+) tests?", output, re.MULTILINE)
        result["tests"] = int(ran.group(1)) if ran else 0
        result["deprecations"] = deprecations(output, copy)
        if docker:
            passed, output = call(["bash", "docker/smoke-test.sh"], copy)
            record("Production stack boots", passed, failures(output))
    return result


# ---- report ----

def outcome(result):
    if result is None:
        return "did not finish"
    failed = [check["name"] for check in result["checks"] if not check["passed"]]
    return "failed: " + ", ".join(failed) if failed else "passed"


def block(lines):
    """A code block, so nothing in the output is read as markdown or a mention."""
    lines = [line.replace("`", "'")[:300] for line in lines]
    if len(lines) > MAX_LINES:
        lines = lines[:MAX_LINES] + [f"... and {len(lines) - MAX_LINES} more"]
    return "\n".join(["```text", *lines, "```"])


def render(results, run_url, date):
    """The issue body. `results` maps each set to its result, or None."""
    state = {which: outcome(results.get(which)) for which in SETS}
    parts = [
        f"<!-- state: {json.dumps(state)} -->",
        f"Last run {date} ([log]({run_url})). A weekly check rewrites this text, and "
        "comments when a result changes. It never blocks a pull request. Decisions "
        "and past attempts are in `DEPENDENCIES.md`.",
    ]
    for which, title in SETS.items():
        result = results.get(which)
        parts += [f"## {title}", f"**{state[which].capitalize()}**"]
        if result is None:
            parts.append("See the log.")
            continue
        for check in result["checks"]:
            parts.append(f"- {'Passed' if check['passed'] else '**Failed**'}: {check['name']}")
            if check["details"]:
                parts.append(block(check["details"]))
        if "tests" in result:
            parts.append(f"{result['tests']:,} tests ran.")
        if result["changes"]:
            parts += ["Different from the lock files:", "\n".join(
                ["| Package | Locked | Tried |", "|---|---|---|"]
                + [f"| {name} | {old or 'none'} | {new or 'none'} |"
                   for name, old, new in result["changes"]])]
        else:
            parts.append("Same versions as the lock files.")
        if result["deprecations"]:
            parts += ["Our code uses things that a later version removes:",
                      block(result["deprecations"])]
    return "\n\n".join(parts) + "\n", state


def changed(old_body, state):
    """Lines for a comment: what is different from the last run."""
    match = STATE.search(old_body or "")
    try:
        before = json.loads(match.group(1)) if match else {}
    except ValueError:
        before = {}
    return [f"- {SETS[which]}: {before.get(which, 'not run')} → {now}"
            for which, now in state.items() if before.get(which) != now]


def gh(*arguments, body=None):
    return subprocess.run(["gh", *arguments], check=True, text=True, input=body,
                          stdout=subprocess.PIPE).stdout


def report(folder, run_url, date, publish):
    results = {}
    for path in Path(folder).rglob("*.json"):
        result = json.loads(path.read_text())
        results[result["set"]] = result
    body, state = render(results, run_url, date)
    print(body)
    if not publish:
        return
    gh("label", "create", LABEL, "--force", "--color", "0366d6",
       "--description", "Results of the weekly dependency check")
    found = json.loads(gh("issue", "list", "--state", "all", "--label", LABEL,
                          "--json", "number,title,body"))
    issue = next((item for item in found if item["title"] == TITLE), None)
    if issue is None:
        gh("issue", "create", "--title", TITLE, "--label", LABEL, "--body-file", "-", body=body)
        return
    number = str(issue["number"])
    gh("issue", "edit", number, "--body-file", "-", body=body)
    news = changed(issue["body"], state)
    if news:
        gh("issue", "comment", number, "--body-file", "-",
           body=f"Changed on {date} ([log]({run_url})):\n\n" + "\n".join(news) + "\n")


def main():
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    one = commands.add_parser("run")
    one.add_argument("set", choices=SETS)
    one.add_argument("--docker", action="store_true")
    one.add_argument("--output", type=Path, help="also write the result as JSON")
    two = commands.add_parser("report")
    two.add_argument("folder")
    two.add_argument("--run-url", required=True)
    two.add_argument("--date", required=True)
    two.add_argument("--publish", action="store_true", help="update the GitHub issue")
    options = parser.parse_args()

    if options.command == "report":
        report(options.folder, options.run_url, options.date, options.publish)
        return 0
    result = run(options.set, options.docker)
    if options.output:
        options.output.write_text(json.dumps(result, indent=1))
    for name, old, new in result["changes"]:
        print(f"{name}: {old or 'none'} -> {new or 'none'}")
    for check in result["checks"]:
        print("PASS" if check["passed"] else "FAIL", check["name"])
        for line in check["details"]:
            print("    ", line)
    for line in result["deprecations"]:
        print("DEPRECATED", line)
    return 0 if all(check["passed"] for check in result["checks"]) else 1


if __name__ == "__main__":
    sys.exit(main())
