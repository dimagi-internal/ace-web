"""Pydantic v2 schemas for the auth surface JSON endpoints.

Only the JSON-returning auth endpoints get schemas here.  Browser-redirect
endpoints (Connect OAuth initiate/callback) stay as plain Django views and have no Pydantic schemas.

**Endpoints covered:**
- ``GET  /api/auth/me``             → ``MeOut``  (v2 endpoint)
- ``POST /auth/test-login/``        → ``TestLoginIn``  (dev-only)

``WorkspaceRefOut`` is re-used from ``apps.common.schemas`` for the
workspace list embedded in ``MeOut``.
"""
from __future__ import annotations

from apps.common.schemas import StrictModel, WorkspaceRefOut

# ── Current user (v2) ─────────────────────────────────────────────────────────


class UiAnalyticsOut(StrictModel):
    """Where the browser sends UI analytics: ace-web's own Umami website.

    Absent (``null``) when analytics is off. docs/architecture/analytics.md.
    """

    host_url: str
    website_id: str


class MeOut(StrictModel):
    """GET /api/auth/me — minimal current-user info.

    ``workspaces`` lists every workspace the user is a member of,
    ordered by the workspace display name.  Useful for workspace
    selectors, nav headers, and determining default workspace slug.
    """

    id: int
    email: str
    display_name: str
    is_staff: bool = False
    workspaces: list[WorkspaceRefOut] = []
    ui_analytics: UiAnalyticsOut | None = None


# ── Dev-only test login ───────────────────────────────────────────────────────


class DevLoginIn(StrictModel):
    """POST /auth/test-login/ body.

    Available only when ``DEBUG=True``; never registered on production.
    Authenticates the named email directly, creating the user if needed.

    Named ``DevLoginIn`` (not ``TestLoginIn``) to avoid pytest's automatic
    collection of classes whose names start with ``Test``.
    """

    email: str
    display_name: str = ""
