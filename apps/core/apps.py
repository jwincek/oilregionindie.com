from django.apps import AppConfig


class CoreConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.core"
    verbose_name = "Core"

    def ready(self):
        import apps.core.signals  # noqa: F401
        import apps.core.checks  # noqa: F401

        from django.db.models.signals import post_save

        from . import image_utils, leftovers
        from .word_filter import review_after_saving

        leftovers.connect()
        post_save.connect(review_after_saving, dispatch_uid="word_filter")
        image_utils.limit_image_size()
