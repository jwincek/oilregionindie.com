from allauth.account.signals import user_signed_up
from django.conf import settings
from django.db.models.signals import post_save
from django.dispatch import receiver
from django.utils.http import url_has_allowed_host_and_scheme

from .models import BlockedWord, UserProfile
from .names import report_page_name
from .word_filter import ask_for_review

# Session key: the page somebody was on when they decided to sign up.
CAME_FROM = "signed_up_from"


@receiver(post_save, sender=settings.AUTH_USER_MODEL)
def create_user_profile(sender, instance, created, **kwargs):
    """Auto-create a UserProfile whenever a new User is created."""
    if created:
        UserProfile.objects.get_or_create(user=instance)


@receiver(user_signed_up)
def remember_where_they_were(sender, request, **kwargs):
    """New members confirm their email and see the welcome page, which links back."""
    page = request.POST.get("next", "") if request else ""
    if url_has_allowed_host_and_scheme(
        page, allowed_hosts={request.get_host()} if request else None,
        require_https=bool(request and request.is_secure()),
    ):
        request.session[CAME_FROM] = page


@receiver(user_signed_up)
def check_new_username(sender, user, **kwargs):
    """Refused words never get this far (see AccountAdapter). Others need a look."""
    if found := BlockedWord.find_in(user.username):
        ask_for_review("user", user.pk, "", {word.word for word, part in found}, f"New username: {user.username}")
    report_page_name(user)
