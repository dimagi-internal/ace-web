from django.db import models


class SystemConfig(models.Model):
    """Simple key-value store for per-instance settings that need to survive
    container restarts. It holds no credentials."""

    key = models.CharField(max_length=100, unique=True)
    value = models.TextField()
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "common_system_config"

    def __str__(self):
        return self.key
