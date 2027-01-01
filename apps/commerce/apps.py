from django.apps import AppConfig


class CommerceConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.commerce"
    verbose_name = "Commerce"

    def ready(self):
        from apps.core.account_deletion import register_deletion_check, register_page_deletion_check

        from . import signals  # noqa: F401
        from .models import unshipped_page_sales_problem, unshipped_sales_problem

        register_deletion_check(unshipped_sales_problem)
        register_page_deletion_check(unshipped_page_sales_problem)
