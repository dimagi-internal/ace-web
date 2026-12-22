from django.db import models


class Actor(models.TextChoices):
    """Who made a request, from its credential alone."""

    PERSON = "person"  # a signed-in browser session
    AGENT = "agent"  # a token or an MCP call: an AI agent or other software
    UNCLEAR = "unclear"  # no credential to tell by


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
    #: truncated HMAC of the session key or bearer token: counts visits, never
    #: reversible to either
    visit = models.CharField(max_length=16, blank=True, default="")
    #: who made it (`middleware._actor`). Blank only for a row written before this
    #: was recorded; `unclear` is a request that shows neither (nobody signed in).
    #: A database default, so a task still running older code can write a row.
    actor = models.CharField(max_length=8, choices=Actor, blank=True, default="", db_default="")

    class Meta:
        db_table = "analytics_area_requests"
        indexes = [models.Index(fields=["area", "created_at"])]
