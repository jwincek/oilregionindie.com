from wagtail.search.backends import get_search_backend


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
