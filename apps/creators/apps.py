from django.apps import AppConfig


class CreatorsConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.creators"
    verbose_name = "Creators"

    def ready(self):
        import apps.creators.signals  # noqa: F401
        from apps.core.profile_types import register_profile_type

        register_profile_type(
            "creator", self.get_model("CreatorProfile"),
            follow_field="followed_creators", name_field="display_name",
        )
