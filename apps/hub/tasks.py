"""
Django Q async tasks for the hub app.
"""

from apps.hub.digest import send_all_digests


def send_weekly_digests():
    """
    Task for Django Q scheduler — sends weekly digests.
    Registered by the setup_schedules command.
    """
    sent, skipped = send_all_digests()
    return f"Sent {sent} digests, skipped {skipped}"
