from django.apps import AppConfig


class HubConfig(AppConfig):
    """Site-wide surfaces that draw on several feature apps at once.

    Hub sits above the feature apps: it may import any of them, and nothing
    in ``apps`` imports it.
    """

    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.hub"
    verbose_name = "Hub"
