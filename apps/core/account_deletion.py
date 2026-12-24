"""
Reasons an account can't be deleted yet.

Apps register a check in AppConfig.ready(), so core can ask without importing
them. A check takes the user and returns a sentence to show them, or None.
"""

_checks = []


def register_deletion_check(check):
    _checks.append(check)


def deletion_problem(user):
    """The first reason not to delete this account now, or None."""
    return next(filter(None, (check(user) for check in _checks)), None)
