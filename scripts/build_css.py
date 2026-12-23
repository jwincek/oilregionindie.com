#!/usr/bin/env python3
"""
Build static/css/site.css from the Tailwind classes the site uses.

    python3 scripts/build_css.py            build it once
    python3 scripts/build_css.py --watch    rebuild whenever a template changes
    python3 scripts/build_css.py --check    fail if it is out of date (CI)

Run it after using a class the site didn't use before, and commit the result.
It needs only Python 3.9 or later. The first run downloads Tailwind's own
standalone program (about 45 MB) into .tailwind/ and checks it, so there is no
Node or npm to install.
"""

import argparse
import hashlib
import os
import platform
import subprocess
import sys
import tempfile
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CONFIG = ROOT / "tailwind" / "tailwind.config.js"
SOURCE = ROOT / "tailwind" / "site.css"
OUTPUT = ROOT / "static" / "css" / "site.css"
CACHE = ROOT / ".tailwind"

VERSION = "3.4.17"
URL = "https://github.com/tailwindlabs/tailwindcss/releases/download/v{}/{}"
# From sha256sums.txt in the same release. Update these with VERSION.
CHECKSUMS = {
    "tailwindcss-linux-arm64": "69b1378b8133192d7d2feb12a116fa12d035594f58db3eff215879e4ad8cf39b",
    "tailwindcss-linux-x64": "7d24f7fa191d2193b78cd5f5a42a6093e14409521908529f42d80b11fde1f1d4",
    "tailwindcss-macos-arm64": "a1d0c7985759accca0bf12e51ac1dcbf0f6cf2fffb62e6e0f62d091c477a10a3",
    "tailwindcss-macos-x64": "6cbdad74be776c087ffa5e9a057512c54898f9fe8828d3362212dfe32fc933a3",
    "tailwindcss-windows-arm64.exe": "76f516476784c00f1562160b5758e3d8f0e6c48957efb26b5b50fbdfd76aa382",
    "tailwindcss-windows-x64.exe": "67f1c5e3f5a03406a7bf5badf5ada09b79f3ae78ec43450c15f7e983068da346",
}


def program_name(system=None, machine=None):
    system = system or platform.system()
    machine = (machine or platform.machine()).lower()
    kind = {"Darwin": "macos", "Linux": "linux", "Windows": "windows"}.get(system)
    chip = {"x86_64": "x64", "amd64": "x64", "arm64": "arm64", "aarch64": "arm64"}.get(machine)
    if not kind or not chip:
        sys.exit(f"Tailwind has no standalone program for {system} on {machine}.")
    return f"tailwindcss-{kind}-{chip}" + (".exe" if kind == "windows" else "")


def is_genuine(path, name):
    return hashlib.sha256(path.read_bytes()).hexdigest() == CHECKSUMS[name]


def get_program():
    """The path of a checked copy of Tailwind, downloading it if need be."""
    name = program_name()
    program = CACHE / VERSION / name
    if program.exists() and is_genuine(program, name):
        return program

    print(f"Downloading Tailwind {VERSION}...", file=sys.stderr)
    program.parent.mkdir(parents=True, exist_ok=True)
    partial = program.with_name(name + ".partial")
    with urllib.request.urlopen(URL.format(VERSION, name), timeout=60) as response:
        partial.write_bytes(response.read())
    if not is_genuine(partial, name):
        partial.unlink()
        sys.exit("The downloaded file doesn't match its checksum, so it wasn't used.")
    partial.chmod(0o755)
    os.replace(partial, program)
    return program


def build(output, *extra):
    result = subprocess.run([
        str(get_program()), "--config", str(CONFIG),
        "--input", str(SOURCE), "--output", str(output), *extra,
    ], cwd=ROOT, env={**os.environ, "BROWSERSLIST_IGNORE_OLD_DATA": "1"})
    if result.returncode:
        sys.exit(result.returncode)


def is_current():
    with tempfile.TemporaryDirectory() as folder:
        fresh = Path(folder) / "site.css"
        build(fresh)
        # Compare text, so Windows line endings don't count as a change.
        return OUTPUT.exists() and fresh.read_text("utf-8") == OUTPUT.read_text("utf-8")


def main():
    parser = argparse.ArgumentParser(description="Build static/css/site.css.")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--watch", action="store_true", help="rebuild whenever a template changes")
    group.add_argument("--check", action="store_true", help="fail if the file is out of date")
    options = parser.parse_args()

    if options.check:
        if not is_current():
            sys.exit("static/css/site.css is out of date. Run python3 scripts/build_css.py "
                     "and commit the result.")
        print("static/css/site.css is up to date.")
    else:
        try:
            build(OUTPUT, *(["--watch"] if options.watch else []))
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
