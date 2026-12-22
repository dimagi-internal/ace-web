from django.apps import AppConfig


class AnalyticsConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.analytics"
    label = "ace_analytics"

    def ready(self) -> None:
        from . import error_reports

        error_reports.install()
