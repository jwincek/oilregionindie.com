from django.dispatch import receiver

from apps.core.account_deletion import page_handed_over

from .models import OrderItem


@receiver(page_handed_over)
def keep_sales_private(sender, page, **kwargs):
    """
    Past sales were the old owner's, and hold buyers' names and addresses. Cut
    them loose from the page, as deleting it would, so the new owner can't see them.
    """
    OrderItem.objects.filter(creator__pk=page.pk).update(creator=None)
