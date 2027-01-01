#!/usr/bin/env python
"""Django's command-line utility for administrative tasks."""
import os
import sys
from pathlib import Path


def require_python():
    """Say what's wrong; otherwise old versions fail on a missing package."""
    if sys.version_info < (3, 13):
        sys.exit(
            "This project needs Python 3.13 or newer, and this is Python "
            + ".".join(map(str, sys.version_info[:2]))
            + ". Make the virtual environment again with a newer one."
        )


def allow_first_setup():
    """The setup wizard writes .env, so it has to start without one."""
    if sys.argv[1:2] == ["setup"] and not Path(__file__).with_name(".env").exists():
        os.environ.setdefault("DJANGO_SECRET_KEY", "only-while-setup-runs")


def main():
    require_python()
    allow_first_setup()
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
    try:
        from django.core.management import execute_from_command_line
    except ImportError as exc:
        raise ImportError(
            "Couldn't import Django. Are you sure it's installed and "
            "available on your PYTHONPATH environment variable? Did you "
            "forget to activate a virtual environment?"
        ) from exc
    execute_from_command_line(sys.argv)


if __name__ == "__main__":
    main()
