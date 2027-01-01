"""
The kinds of public profile on the site, such as creators and venues.

Following, blocking, claiming, removal requests, and availability work the
same way for each kind. Apps register their profile model in
AppConfig.ready(), so core can look one up by key without importing the app.
"""

from dataclasses import dataclass


@dataclass(frozen=True)
class ProfileType:
    # Appears in URLs, and names the ProfileAvailability field for this type.
    key: str
    # A PublishableProfile subclass whose str() is the public name.
    model: type
    # The UserProfile many-to-many field that holds followed profiles.
    follow_field: str
    # The model's field that holds the public name.
    name_field: str


_registry = {}


def register_profile_type(key, model, follow_field, name_field):
    _registry[key] = ProfileType(key, model, follow_field, name_field)


def get_profile_type(key):
    """The registered type for ``key``, or None."""
    return _registry.get(key)


def all_profile_types():
    return list(_registry.values())
