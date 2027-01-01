import logging
from types import SimpleNamespace
from urllib.parse import urlsplit

from allauth.account.adapter import DefaultAccountAdapter
from allauth.core import context as allauth_context
from allauth.core import ratelimit
from django.conf import settings
from django.contrib import messages
from django.core.exceptions import ValidationError
from django.urls import reverse

from .models import BlockedWord
from .names import problem_with
from .request_ip import client_ip

logger = logging.getLogger(__name__)


class AccountAdapter(DefaultAccountAdapter):
    def get_client_ip(self, request):
        """
        Count allauth's sign-in and signup limits per visitor. Its default is
        REMOTE_ADDR, which behind nginx is the same address for everyone.
        """
        return client_ip(request)

    def clean_username(self, username, shallow=False):
        username = super().clean_username(username, shallow)
        BlockedWord.refuse(BlockedWord.find_in(username))
        if problem := problem_with(username):  # it's shown until they set a display name
            raise ValidationError(problem)
        return username

    def get_password_change_redirect_url(self, request):
        return reverse("preferences")

    # allauth names the site from Django's Site record, which stays
    # "example.com" on a new install. Use the same name as our other emails.

    def format_email_subject(self, subject):
        return f"[{settings.WAGTAIL_SITE_NAME}] {subject}"

    def send_mail(self, template_prefix, email, context):
        site = SimpleNamespace(
            name=settings.WAGTAIL_SITE_NAME,
            domain=urlsplit(settings.WAGTAILADMIN_BASE_URL).netloc,
        )
        try:
            super().send_mail(template_prefix, email, {"current_site": site, **context})
        except OSError as error:  # includes every SMTP error
            self._email_failed(email, error)

    def add_message(self, request, level, message_template=None, *args, **kwargs):
        if message_template == "account/messages/email_confirmation_sent.txt" and getattr(
            request, "account_email_failed", False
        ):
            return  # allauth says it was sent, whatever happened
        super().add_message(request, level, message_template, *args, **kwargs)

    def _email_failed(self, email, error):
        """
        By now a new account is already saved, so an error page would leave
        its owner stuck. Say what happened, and let them ask again right away.
        """
        # Only the kind of error: the full text can include the address.
        logger.error("Could not send an account email: %s", type(error).__name__)
        request = allauth_context.request
        if request is None:
            return
        request.account_email_failed = True
        ratelimit.clear(request, action="confirm_email", key=email.lower())
        messages.error(
            request,
            "We couldn't send your email just now. Please wait a few minutes and try "
            "again. If you've just signed up, your account is saved: sign in, and "
            "we'll send the confirmation link again.",
            fail_silently=True,
        )
