"""The desktop and phone menus must offer the same links."""

import re

from django.test import TestCase
from django.urls import reverse

from apps.creators.tests.helpers import make_creator, make_user


class NavLinksTest(TestCase):
    def menus(self, user=None):
        if user:
            self.client.force_login(user)
        html = self.client.get(reverse("events:listing")).content.decode()
        nav = html[html.index("<nav"):html.index("</nav>")]
        desktop, phone = nav.split("<!-- Mobile menu -->")
        # The site name links home from the shared header, not from a menu.
        return [set(re.findall(r'href="([^"]+)"', part)) - {"/"} for part in (desktop, phone)]

    def test_visitor(self):
        desktop, phone = self.menus()
        self.assertEqual(desktop, phone)
        self.assertIn(reverse("map"), phone)

    def test_new_member(self):
        desktop, phone = self.menus(make_user())
        self.assertEqual(desktop, phone)
        self.assertIn(reverse("notifications"), phone)

    def test_staff_creator(self):
        desktop, phone = self.menus(make_creator(user=make_user(is_staff=True)).user)
        self.assertEqual(desktop, phone)
        self.assertIn(reverse("events:booking_inbox"), phone)
        self.assertIn(reverse("admin_dashboard"), phone)
