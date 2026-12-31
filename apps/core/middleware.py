from django.conf import settings
from django.contrib.auth import logout
from django.http import HttpResponseBadRequest
from django.shortcuts import redirect


class HideFromSearchMiddleware:
    """
    With HIDE_FROM_SEARCH on, ask search engines not to list any page.
    robots.txt still lets them in: they have to load a page to see this.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        if settings.HIDE_FROM_SEARCH:
            response.headers["X-Robots-Tag"] = "noindex, nofollow"
        return response


class SuspensionMiddleware:
    """
    Check if the current user is suspended. If so, log them out
    and redirect to a suspension notice page.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if (
            request.user.is_authenticated
            and hasattr(request.user, "profile")
            and request.user.profile.is_suspended
        ):
            # Allow logout and static files
            if request.path not in ("/accounts/logout/", "/suspended/"):
                logout(request)
                return redirect("/suspended/")

        return self.get_response(request)


FORM_TYPES = ("application/x-www-form-urlencoded", "multipart/form-data")


class NullByteMiddleware:
    """
    Refuse requests with a null byte in the address or a form field. No browser
    sends one, and PostgreSQL can't store or search for it, so any view that
    passed one on would fail with a server error.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if "\x00" in request.path or self._in(request.GET):
            return HttpResponseBadRequest("Bad request")
        return self.get_response(request)

    def process_view(self, request, view, args, kwargs):
        # A csrf_exempt view, like the Stripe webhook, may need the raw body,
        # which can't be read once the form has been.
        if getattr(view, "csrf_exempt", False) or request.content_type not in FORM_TYPES:
            return None
        if self._in(request.POST):
            return HttpResponseBadRequest("Bad request")
        return None

    @staticmethod
    def _in(data):
        return any(
            "\x00" in text
            for key, values in data.lists() for text in (key, *values)
        )
