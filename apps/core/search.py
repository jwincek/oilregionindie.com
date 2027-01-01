from django.db.models import Case, IntegerField, Q, When
from wagtail.search.backends import get_search_backend


TOP = 50  # how many of the best text matches keep their order


def by_labels(qs, query, fields, choices=()):
    """
    Rows where every word is part of one of ``fields``, such as the names of a
    creator's skills, or of the label of one of the ``choices`` fields.
    Full-text search knows only the words a person wrote about themselves.
    """
    words = query.lower().split()[:6]
    if len(query) < 3 or not words:
        return qs.none()
    for word in words:
        if len(word) > 3:
            word = word.removesuffix("s")  # "jewelers"
        match = Q()
        for field in fields:
            match |= Q(**{f"{field}__icontains": word})
        for field in choices:
            values = [v for v, label in qs.model._meta.get_field(field).flatchoices if word in label.lower()]
            match |= Q(**{f"{field}__in": values})
        qs = qs.filter(match)  # one at a time: each word can match another skill
    return qs


def with_labels(qs, query, found, fields, choices=()):
    """Add the by_labels() rows after those that search_or_contains() found."""
    extra = set(by_labels(qs, query, fields, choices).values_list("pk", flat=True))
    if not extra:
        return found
    best = [row.pk for row in found[:TOP]]
    rest = set() if len(best) < TOP else {row.pk for row in found[TOP:]}
    order = Case(
        *(When(pk=pk, then=i) for i, pk in enumerate(best)),
        default=TOP, output_field=IntegerField(),
    )
    return (
        qs.filter(pk__in=extra | rest | set(best))
        .annotate(search_order=order).order_by("search_order", *qs.model._meta.ordering)
    )


def search_or_contains(qs, query, contains):
    """
    Full-text search, or else the rows that match ``contains``. Full-text search
    misses parts of words, and can fail on odd input.
    """
    try:
        found = get_search_backend().search(query, qs)
        if found.count():
            return found
    except Exception:
        pass
    return qs.filter(contains)
