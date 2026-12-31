from django.apps import AppConfig


class CoreConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.core"
    verbose_name = "Core"

    def ready(self):
        import apps.core.signals  # noqa: F401
        import apps.core.checks  # noqa: F401

        from . import leftovers

        leftovers.connect()
