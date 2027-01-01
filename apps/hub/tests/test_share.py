"""The Share button, and what a shared link shows elsewhere."""

from datetime import datetime
from unittest import skipUnless
from zoneinfo import ZoneInfo

from django.conf import settings
from django.test import TestCase

from apps.commerce.tests.helpers import make_product
from apps.creators.tests.helpers import make_creator, make_user
from apps.events.tests.helpers import make_event
from apps.venues.tests.helpers import make_venue

BUTTON = 'x-data="shareButton"'


class ShareButtonTest(TestCase):
    def page(self, item):
        return self.client.get(item.get_absolute_url())

    def test_visitors_can_share_public_pages(self):
        owner = make_user()
        event = make_event(created_by=owner, title='Songs & "Stories"')
        for item in (event, make_creator(display_name="Sam"), make_venue(name="Town Hall")):
            with self.subTest(item=item):
                response = self.page(item)
                self.assertContains(response, BUTTON, count=1)
                self.assertContains(response, f'data-url="http://testserver{item.get_absolute_url()}"')
        response = self.page(event)
        self.assertContains(response, 'data-title="Songs &amp; &quot;Stories&quot;"')
        self.assertContains(response, "sharer.php?u=http%3A%2F%2Ftestserver%2Fevents%2F")
        self.assertContains(response, "mailto:?subject=Songs%20%26%20%22Stories%22&amp;body=")

    def test_pages_others_cannot_see_have_no_button(self):
        owner = make_user()
        event = make_event(created_by=owner, is_published=False)
        creator = make_creator(user=owner, publish_status="draft")
        venue = make_venue(user=owner, publish_status="draft")
        self.client.force_login(owner)
        for url in (
            event.get_absolute_url(), creator.get_absolute_url(), venue.get_absolute_url(),
        ):
            with self.subTest(url=url):
                response = self.client.get(url)
                self.assertEqual(response.status_code, 200)
                self.assertNotContains(response, BUTTON)

    @skipUnless(settings.FEATURE_COMMERCE, "the shop is off")
    def test_product_link_shows_its_price(self):
        response = self.page(make_product(title="Mug", price_cents=1800))
        self.assertContains(response, BUTTON, count=1)
        self.assertContains(response, 'property="og:description" content="$18.00')


class EventPreviewTest(TestCase):
    def test_says_when_where_and_whether_it_is_still_on(self):
        event = make_event(
            venue=make_venue(name="Town Hall"),
            start_datetime=datetime(2027, 7, 3, 19, 30, tzinfo=ZoneInfo(settings.TIME_ZONE)),
        )
        line = "Saturday, July 3, 2027, 7:30 PM, Town Hall"
        self.assertEqual(event.share_summary, line)
        event.status = "cancelled"
        event.save()
        response = self.client.get(event.get_absolute_url())
        self.assertContains(response, f'property="og:description" content="Cancelled: {line}"')
