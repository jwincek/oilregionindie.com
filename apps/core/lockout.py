"""
Sign-in lockout hooks for django-axes, named by AXES_* in settings.
"""

from allauth.account.utils import filter_users_by_email
from axes.helpers import get_cool_off
from django.shortcuts import render


def lockout_username(request, credentials):
    """
    The name an attempt is counted under: always the account's username.

    Django passes what was typed as "username" or "email" depending on the
    form. Recording and checking must agree, or nobody is ever locked out,
    and typing the email instead of the username must not give a fresh count.
    """
    credentials = credentials or {}
    typed = credentials.get("username") or credentials.get("email") or ""
    if "@" in typed:
        users = filter_users_by_email(typed, prefer_verified=True)
        if users:
            typed = users[0].get_username()
    return typed.lower()


def lockout_response(request, original_response, credentials):
    minutes = round(get_cool_off(request).total_seconds() / 60)
    return render(
        request, "account/lockout.html", {"cooloff_minutes": minutes}, status=429,
    )
