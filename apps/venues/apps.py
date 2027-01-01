from django.apps import AppConfig


class VenuesConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.venues"
    verbose_name = "Venues"

    def ready(self):
        from apps.core.profile_types import register_profile_type

        register_profile_type(
            "venue", self.get_model("VenueProfile"),
            follow_field="followed_venues", name_field="name",
        )
