from types import SimpleNamespace
from urllib.parse import urlsplit

from allauth.account.adapter import DefaultAccountAdapter
from django.conf import settings
from django.urls import reverse

from .request_ip import client_ip


class AccountAdapter(DefaultAccountAdapter):
    def get_client_ip(self, request):
        """
        Count allauth's sign-in and signup limits per visitor. Its default is
        REMOTE_ADDR, which behind nginx is the same address for everyone.
        """
        return client_ip(request)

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
        super().send_mail(template_prefix, email, {"current_site": site, **context})
