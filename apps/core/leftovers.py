"""
Erase uploaded files and addresses once nothing uses them.

Django removes a row but leaves its file, which still opens at its old
address, and the Address it pointed to, which may be someone's home. This
covers every model in our apps, including new ones. Wagtail looks after its
own images and documents.

Something shared is kept until its last user is gone: a duplicated event has
the same poster file as the original.
"""

from django.apps import apps
from django.db import transaction
from django.db.models import FileField, ForeignKey
from django.db.models.signals import post_delete, post_save, pre_save

from .models import Address

BEFORE = "_leftovers_before"


def _is_tracked(field):
    return isinstance(field, FileField) or (
        isinstance(field, ForeignKey) and field.related_model is Address)


def _tracked_fields():
    """Each of our models that has files or addresses, with those fields."""
    found = {}
    for model in apps.get_models():
        # History rows have an instance_type. They don't keep anything alive.
        if model.__module__.startswith("apps.") and not hasattr(model, "instance_type"):
            fields = [f for f in model._meta.concrete_fields if _is_tracked(f)]
            if fields:
                found[model] = fields
    return found


def _value(instance, field):
    """A file's name or an address's pk. Empty if there is none."""
    value = getattr(instance, field.attname)
    return value.name if isinstance(field, FileField) else value


def _in_use(value, is_file):
    return any(
        model._base_manager.filter(**{field.attname: value}).exists()
        for model, fields in _tracked_fields().items()
        for field in fields if isinstance(field, FileField) == is_file
    )


def _erase(field, value):
    is_file = isinstance(field, FileField)
    if _in_use(value, is_file):
        return
    if is_file:
        field.storage.delete(value)
    else:
        Address.objects.filter(pk=value).delete()


def _erase_later(field, value):
    # Only once the change is certain: a file can't be rolled back. If storage
    # fails, Django logs the error and the page still works.
    if value:
        # Not a partial: Django's error message needs the function's name.
        transaction.on_commit(lambda: _erase(field, value), robust=True)


def _remember(sender, instance, raw=False, update_fields=None, **kwargs):
    fields = [
        f for f in _tracked_fields()[sender]
        if update_fields is None or f.name in update_fields or f.attname in update_fields
    ]
    if raw or instance._state.adding or not fields:
        return
    # From the database: a form has already changed the instance.
    row = sender._base_manager.filter(pk=instance.pk).values(*(f.attname for f in fields)).first()
    if row:
        setattr(instance, BEFORE, [(f, row[f.attname]) for f in fields])


def _after_save(sender, instance, **kwargs):
    for field, old in instance.__dict__.pop(BEFORE, ()):
        if old != _value(instance, field):
            _erase_later(field, old)


def _after_delete(sender, instance, **kwargs):
    for field in _tracked_fields()[sender]:
        _erase_later(field, _value(instance, field))


def connect():
    for model in _tracked_fields():
        for signal, receiver in (
            (pre_save, _remember), (post_save, _after_save), (post_delete, _after_delete),
        ):
            signal.connect(receiver, sender=model, dispatch_uid=f"leftovers-{receiver.__name__}")
