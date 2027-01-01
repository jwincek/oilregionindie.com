"""Inviting somebody to help manage a band's or venue's page."""

from datetime import timedelta

from allauth.account.models import EmailAddress
from django.core import mail
from django.core.cache import cache
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.core.models import ManagerInvitation, Notification
from apps.core.newcomers import is_unvouched
from apps.core.tasks import prune_old_data
from apps.events.tests.helpers import make_creator, make_user, make_venue


def confirm_email(user, email):
    user.email = email
    user.save()
    EmailAddress.objects.create(user=user, email=email, verified=True, primary=True)
    return user


class InvitationTestCase(TestCase):
    def setUp(self):
        cache.clear()
        self.owner = confirm_email(make_user(), "owner@example.com")
        self.friend = confirm_email(make_user(), "Friend@example.com")
        self.band = make_creator(user=self.owner, display_name="The Band", profile_type="band")
        self.client.force_login(self.owner)

    def url(self, name, *args, page=None, kind="creator"):
        return reverse(name, args=[kind, (page or self.band).slug, *args])

    def invite(self, email="friend@example.com", **kwargs):
        return self.client.post(self.url("invite_manager", **kwargs), {"email": email})

    def answer(self, invitation, answer, user=None):
        self.client.force_login(user or self.friend)
        return self.client.post(reverse("manager_invitation", args=[invitation.pk]), {answer: "1"})


class AcceptingTest(InvitationTestCase):
    def test_from_invitation_to_manager(self):
        venue = make_venue(user=self.owner, name="The Hall")
        for page, kind in ((self.band, "creator"), (venue, "venue")):
            with self.subTest(kind=kind):
                mail.outbox.clear()
                self.client.force_login(self.owner)
                self.assertContains(self.invite(page=page, kind=kind), "friend@example.com")
                invitation = page.manager_invitations.get()
                link = reverse("manager_invitation", args=[invitation.pk])
                self.assertEqual(mail.outbox[0].to, ["friend@example.com"])
                self.assertIn(link, mail.outbox[0].body)
                self.assertTrue(self.friend.notifications.filter(url=link).exists())
                self.assertFalse(page.can_be_edited_by(self.friend))

                self.client.force_login(self.friend)
                self.assertContains(self.client.get(reverse("notifications")), link)
                edit = reverse(f"{kind}s:edit", args=[page.slug])
                self.assertRedirects(self.answer(invitation, "accept"), edit)
                self.assertTrue(page.can_be_edited_by(self.friend))
                self.assertFalse(page.manager_invitations.exists())
                self.assertTrue(self.owner.notifications.filter(message__contains="accepted").exists())
                self.assertEqual(self.client.get(link).status_code, 404)

    def test_opening_the_link_is_not_an_answer(self):
        self.invite()
        self.client.force_login(self.friend)
        link = reverse("manager_invitation", args=[self.band.manager_invitations.get().pk])
        self.assertContains(self.client.get(link), "Accept")
        self.assertFalse(self.band.managers.exists())

    def test_only_the_confirmed_address_can_answer(self):
        self.invite()
        invitation = self.band.manager_invitations.get()
        link = reverse("manager_invitation", args=[invitation.pk])
        stranger = confirm_email(make_user(), "stranger@example.com")
        pretender = make_user()
        EmailAddress.objects.create(user=pretender, email="x@example.com", verified=True, primary=True)
        EmailAddress.objects.filter(user=self.friend).update(verified=False)
        for user in (stranger, pretender, self.friend):
            response = self.answer(invitation, "accept", user=user)
            self.assertNotContains(response, 'name="accept"')
            self.assertNotContains(response, "friend@example.com", html=False)
        self.client.logout()
        self.client.post(link, {"accept": "1"})
        self.assertContains(self.client.get(link), reverse("account_signup"))
        self.assertFalse(self.band.managers.exists())

    def test_a_newcomer_finds_it_after_signing_up(self):
        self.invite("new@example.com")
        newcomer = confirm_email(make_user(), "new@example.com")
        self.client.force_login(newcomer)
        link = reverse("manager_invitation", args=[self.band.manager_invitations.get().pk])
        self.assertContains(self.client.get(reverse("welcome")), link)

    def test_declining_stops_the_owner_from_asking_again(self):
        self.invite()
        self.answer(self.band.manager_invitations.get(), "decline")
        self.assertFalse(self.band.managers.exists())
        self.client.force_login(self.owner)
        declined = self.band.manager_invitations.get()
        self.client.post(self.url("cancel_manager_invitation", declined.pk))
        self.assertContains(self.invite(), "declined an invitation recently")

    def test_it_stops_working(self):
        def expire(i): ManagerInvitation.objects.update(created_at=timezone.now() - timedelta(days=31))
        def unpublish(i): type(self.band).objects.update(publish_status="suppressed")
        def cancel(i):
            self.client.force_login(self.owner)
            self.client.post(self.url("cancel_manager_invitation", i.pk))
        def change_owner(i): type(self.band).objects.update(user=make_user())
        for change in (expire, unpublish, cancel, change_owner):
            with self.subTest(change=change.__name__):
                ManagerInvitation.objects.all().delete()
                type(self.band).objects.update(publish_status="published", user=self.owner)
                invitation = self.band.manager_invitations.create(
                    email="friend@example.com", invited_by=self.owner)
                change(invitation)
                self.assertEqual(self.answer(invitation, "accept").status_code, 404)
                self.assertFalse(self.band.managers.exists())


class InvitingTest(InvitationTestCase):
    def test_only_the_owner_runs_the_list(self):
        other = make_user()
        self.band.managers.add(self.friend, other)
        invitation = self.band.manager_invitations.create(email="a@example.com", invited_by=self.owner)
        for user in (self.friend, make_user()):
            self.client.force_login(user)
            self.assertEqual(self.client.get(self.url("invite_manager")).status_code, 403)
            self.assertEqual(self.invite("b@example.com").status_code, 403)
            self.client.post(self.url("cancel_manager_invitation", invitation.pk))
            self.client.post(self.url("remove_manager", other.pk))
        self.assertEqual(self.band.managers.count(), 2)
        self.assertEqual(self.band.manager_invitations.count(), 1)
        self.assertEqual(self.client.get(self.url("manager_list")).status_code, 403)
        self.client.force_login(self.friend)
        self.assertNotContains(self.client.get(self.url("manager_list")), "a@example.com")

    def test_addresses_that_make_no_sense(self):
        self.assertContains(self.invite("OWNER@example.com"), "your own address")
        self.invite()
        self.assertContains(self.invite("FRIEND@example.com"), "already invited")
        ManagerInvitation.objects.all().delete()
        self.band.managers.add(self.friend)
        self.assertContains(self.invite(), "already help manage")

    def test_an_expired_invitation_can_be_sent_again(self):
        self.invite()
        ManagerInvitation.objects.update(created_at=timezone.now() - timedelta(days=31), status="declined")
        self.assertContains(self.invite(), "Waiting for an answer")
        self.assertEqual(len(mail.outbox), 2)

    def test_the_page_must_be_approved_first(self):
        self.band.publish_status = "draft"
        self.band.save()
        self.assertEqual(self.invite().status_code, 403)
        self.assertContains(self.client.get(self.url("manager_list")), "once this page is published")

    def test_the_owner_cannot_tell_who_has_an_account_or_blocked_them(self):
        self.friend.profile.blocked_users.add(self.owner)
        shown = []
        for email in ("friend@example.com", "nobody@example.com"):
            self.invite(email)
            shown.append(self.client.get(self.url("manager_list")).content.decode().count("Waiting for an answer"))
        self.assertEqual(shown, [1, 2])
        self.assertEqual([m.to for m in mail.outbox], [["nobody@example.com"]])
        self.assertFalse(self.friend.notifications.exists())
        invitation = self.band.manager_invitations.get(email="friend@example.com")
        self.answer(invitation, "accept")
        self.assertFalse(self.band.managers.exists())

    def test_limits(self):
        for number in range(3):
            self.invite(f"person{number}@example.com")
        self.assertContains(self.invite("one-more@example.com"), "try again tomorrow")
        self.assertEqual(len(mail.outbox), 3)

    def test_one_address_is_not_pestered(self):
        for _ in range(3):
            owner = make_user()
            page = make_creator(user=owner)
            self.client.force_login(owner)
            self.invite(page=page)
        self.client.force_login(self.owner)
        self.assertContains(self.invite(), "more invitations to this address today")
        self.assertEqual(len(mail.outbox), 3)


class LeavingTest(InvitationTestCase):
    def setUp(self):
        super().setUp()
        self.band.managers.add(self.friend)

    def test_the_owner_removes_a_manager(self):
        self.client.post(self.url("remove_manager", self.friend.pk))
        self.assertFalse(self.band.can_be_edited_by(self.friend))
        self.assertTrue(self.friend.notifications.exists())

    def test_a_manager_leaves(self):
        self.client.force_login(self.friend)
        self.assertContains(self.client.get(self.url("manager_list")), "Stop managing this page")
        self.client.post(self.url("leave_page"))
        self.assertFalse(self.band.can_be_edited_by(self.friend))
        self.assertTrue(self.owner.notifications.filter(message__contains="no longer helps").exists())

    def test_managing_an_approved_page_does_not_vouch_for_a_new_account(self):
        self.assertTrue(is_unvouched(self.friend))
        self.assertFalse(is_unvouched(self.owner))


class ErasingTest(InvitationTestCase):
    def test_addresses_are_not_kept(self):
        self.invite()
        self.client.force_login(self.friend)
        self.client.post(reverse("delete_account"), {"confirm": "DELETE"})
        self.assertFalse(ManagerInvitation.objects.exists())

        self.band.manager_invitations.create(email="old@example.com", invited_by=self.owner)
        ManagerInvitation.objects.update(created_at=timezone.now() - timedelta(days=31))
        prune_old_data()
        self.assertFalse(ManagerInvitation.objects.exists())
        self.assertFalse(Notification.objects.filter(recipient=self.friend.pk).exists())
