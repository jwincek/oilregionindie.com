"""Splitting long lists into pages."""

from django.core.paginator import Paginator
from django.db.models import QuerySet


def paginate(request, items, per_page=20):
    """
    The page of items that ?page= asks for. A bad number gives the first page,
    and one past the end gives the last. Print the links with
    includes/_pager.html, and the total with ``page.paginator.count``.

    items is a queryset or Wagtail search results. Querysets also get the
    primary key as a tie-breaker: PostgreSQL returns equal rows in any order,
    so an item could otherwise appear on two pages and another on none.
    """
    if isinstance(items, QuerySet):
        order = items.query.order_by or items.model._meta.ordering
        items = items.order_by(*order, "pk")
    return Paginator(items, per_page).get_page(request.GET.get("page"))
