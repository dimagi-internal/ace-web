"""GET /api/analytics/area-usage — weekly per-area usage for canopy Brain.

Read-only and aggregate. Gated like the System overview (Dimagi staff:
`is_staff` or an allowlisted email domain), authenticated by session or a
personal token, and exposed as an MCP tool.
"""
from __future__ import annotations

from datetime import date, timedelta
from typing import Annotated

from django.http import HttpRequest
from ninja import Query, Router

from apps.api.auth import session_auth
from apps.api.errors import TYPE_FORBIDDEN, TYPE_VALIDATION, ProblemError

from .schemas import AreaUsageReportOut
from .usage import area_usage, last_complete_week, monday_of

router = Router(auth=session_auth, tags=["analytics"])

_WEEK_HELP = ("Any day of the week; the report starts on its Monday (UTC). "
              "Default: the last complete week.")


@router.get(
    "/area-usage",
    response={200: AreaUsageReportOut},
    exclude_none=True,
    summary="Weekly usage per product area (aggregate counts only)",
    openapi_extra={"x-mcp-expose": True},
)
def get_area_usage(
    request: HttpRequest,
    week: Annotated[date | None, Query(description=_WEEK_HELP)] = None,
) -> dict:
    """Weekly usage of each ace-web product area (`.canopy/product-areas.yaml`):
    requests, actions, distinct people and sessions, errors by class and p95
    latency. Counts only — no user, workspace, opp or path ever appears.
    Dimagi staff only."""
    from apps.auth.login_gate import is_internal

    if not is_internal(request.user):
        raise ProblemError(403, "Dimagi staff only", type_=TYPE_FORBIDDEN)
    week_start = monday_of(week) if week else last_complete_week()
    if week_start > monday_of(last_complete_week() + timedelta(days=7)):
        raise ProblemError(422, "week is in the future", type_=TYPE_VALIDATION)
    return area_usage(week_start)
