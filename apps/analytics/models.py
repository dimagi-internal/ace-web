from django.db import models


class AreaRequest(models.Model):
    """One HTTP request ace-web served, reduced to what the weekly area report
    needs (`apps/analytics/usage.py`). Written by `AreaUsageMiddleware`.

    Holds no path, query string, IP, user agent, email or body: only the area
    the manifest mapped it to (or a coarse identifier-free prefix when no area
    claimed it), the outcome, and two opaque keys for distinct counts. The user
    id never leaves ace-web; the report returns counts only. Rows older than
    `ANALYTICS_RETENTION_DAYS` are pruned.
    """

    created_at = models.DateTimeField(db_index=True)
    #: area key from .canopy/product-areas.yaml, "" when no area claims the path
    area = models.CharField(max_length=64, blank=True, default="")
    #: for unmapped requests only: `manifest.unmapped_prefix` (no identifiers)
    prefix = models.CharField(max_length=96, blank=True, default="")
    #: a state-changing method (POST/PUT/PATCH/DELETE)
    is_write = models.BooleanField(default=False)
    status = models.PositiveSmallIntegerField()
    duration_ms = models.PositiveIntegerField()
    #: exception class name or `HTTP<status>` for a 4xx/5xx; never a message
    error_class = models.CharField(max_length=64, blank=True, default="")
    #: the signed-in user's id (not a foreign key: a deleted account keeps its
    #: past counts), null for an anonymous request
    user_id = models.BigIntegerField(null=True, blank=True)
    #: truncated sha256 of the session key or token id: counts visits, never
    #: reversible to either
    visit = models.CharField(max_length=16, blank=True, default="")

    class Meta:
        db_table = "analytics_area_requests"
        indexes = [models.Index(fields=["area", "created_at"])]
