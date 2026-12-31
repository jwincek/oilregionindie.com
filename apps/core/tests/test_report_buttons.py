"""Everything a member can publish has a report button that works."""

from django.test import TestCase
from django.urls import reverse

from apps.commerce.models import ProductGroup
from apps.commerce.tests.helpers import make_product
from apps.community.models import CommunityPost
from apps.core.models import Report
from apps.creators.tests.helpers import make_creator, make_user
from apps.events.models import Endorsement
from apps.events.tests.helpers import make_event
from apps.venues.tests.helpers import make_venue


class ReportButtonTest(TestCase):
    def setUp(self):
        self.owner = make_user()
        self.creator = make_creator(user=self.owner)
        self.venue = make_venue()
        self.event = make_event(created_by=self.owner)
        self.product = make_product(creator=self.creator)
        self.group = ProductGroup.objects.create(
            creator=self.creator, title="Set", group_type="collection", bundle_price_cents=1500)
        self.post = CommunityPost.objects.create(author=make_user(), title="Hi", body="b")
        self.reply = CommunityPost.objects.create(author=self.owner, parent=self.post, body="r")
        self.endorsement = Endorsement.objects.create(
            creator=self.creator, venue=self.venue, author=self.owner, body="Great")
        post_url = reverse("community:detail", args=[self.post.pk])
        self.cases = [
            ("event", self.event, self.event.get_absolute_url()),
            ("product", self.product, self.product.get_absolute_url()),
            ("product", self.group, self.group.get_absolute_url()),
            ("reply", self.reply, post_url),
            ("endorsement", self.endorsement, self.venue.get_absolute_url()),
            ("endorsement", self.endorsement, self.creator.get_absolute_url()),
        ]

    def button(self, kind, item):
        return (f'name="content_type" value="{kind}">\n'
                f'            <input type="hidden" name="content_id" value="{item.pk}">')

    def test_visitors_can_report_and_authors_cannot(self):
        for user, shown in ((make_user(), True), (self.owner, False)):
            self.client.force_login(user)
            for kind, item, url in self.cases:
                with self.subTest(kind=kind, url=url, shown=shown):
                    page = self.client.get(url).content.decode()
                    self.assertEqual(self.button(kind, item) in page, shown)

    def test_without_an_account_report_opens_the_removal_form(self):
        cases = [*self.cases, ("post", self.post, reverse("community:detail", args=[self.post.pk])),
                 ("profile", self.venue, self.venue.get_absolute_url()),
                 ("profile", self.creator, self.creator.get_absolute_url())]
        for kind, item, url in cases:
            with self.subTest(kind=kind, url=url):
                page = self.client.get(url)
                self.assertContains(page, f'{reverse("request_takedown")}?page={url}')
                self.assertNotContains(page, reverse("report_content"))

    def test_reply_report_points_at_the_reply(self):
        self.client.force_login(make_user())
        url = reverse("community:detail", args=[self.post.pk])
        target = f"{url}#reply-{self.reply.pk}"
        page = self.client.get(url)
        self.assertContains(page, f'name="content_url" value="{target}"')
        self.assertContains(page, f'id="reply-{self.reply.pk}"')
        response = self.client.post(reverse("report_content"), {
            "content_type": "reply", "content_id": self.reply.pk,
            "content_url": target, "reason": "rude"})
        self.assertEqual(response.url, target)
        self.assertEqual(Report.objects.get().get_content_type_display(), "Community Reply")
