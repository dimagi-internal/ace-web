"""Response shape of GET /api/analytics/area-usage: counts only.

`extra="forbid"` everywhere, so no field beyond these can be added by accident;
apps/analytics/tests/test_area_usage.py pins the shape and that nothing
identifying can appear.
"""
from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field


class _Closed(BaseModel):
    model_config = ConfigDict(extra="forbid")


class AreaMetricsOut(_Closed):
    """One area's counts for the week. A metric ace-web cannot measure for the
    week's source is omitted, never sent as 0."""

    requests: int | None = Field(None, ge=0, description="HTTP requests served in the area")
    actions: int | None = Field(
        None, ge=0, description="Successful state-changing requests, or audit records")
    people: int | None = Field(None, ge=0, description="Distinct signed-in accounts")
    sessions: int | None = Field(
        None, ge=0, description="Distinct browser sessions or bearer tokens")
    errors: int | None = Field(None, ge=0, description="Requests answered 4xx or 5xx")
    error_classes: dict[str, int] | None = Field(
        None, description="Errors by exception class name or HTTP<status>; never a message")
    p95_ms: int | None = Field(None, ge=0, description="95th percentile server time, milliseconds")


class AreaPartOut(_Closed):
    """One side's part of an area's totals."""

    requests: int = Field(ge=0)
    actions: int = Field(ge=0)
    people: int = Field(ge=0)
    sessions: int = Field(ge=0)
    errors: int = Field(ge=0)


class AreaSplitOut(_Closed):
    person: AreaPartOut = Field(description="Signed-in browser sessions")
    agent: AreaPartOut = Field(description="Personal tokens and MCP calls")


class AreaUsageOut(_Closed):
    key: str
    metrics: AreaMetricsOut
    by_actor: AreaSplitOut | None = Field(
        None, description="Parts of the totals; requests nobody signed in to make are in neither. "
                          "Omitted for a week holding requests from before this was recorded")


class MetricDefinitionOut(_Closed):
    version: int = Field(ge=1, description="Raised when the way the metric is counted changes")
    means: str = Field(max_length=300)


class UnmappedPrefixOut(_Closed):
    prefix: str
    requests: int = Field(ge=0)


class UnmappedOut(_Closed):
    requests: int | None = Field(None, ge=0)
    top_prefixes: list[UnmappedPrefixOut]


class AreaUsageReportOut(_Closed):
    product: str
    week_start: str = Field(description="The Monday (UTC) the week starts")
    generated_at: str = Field(description="When these numbers were counted")
    complete: bool = Field(description="False when part of the week is not in the count")
    definitions: dict[str, MetricDefinitionOut] = Field(description="What each metric counts")
    source: list[str] = Field(description="request_log or audit_trail")
    areas: list[AreaUsageOut]
    unmapped: UnmappedOut
