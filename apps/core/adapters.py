from allauth.account.adapter import DefaultAccountAdapter

from .request_ip import client_ip


class AccountAdapter(DefaultAccountAdapter):
    def get_client_ip(self, request):
        """
        Count allauth's sign-in and signup limits per visitor. Its default is
        REMOTE_ADDR, which behind nginx is the same address for everyone.
        """
        return client_ip(request)
