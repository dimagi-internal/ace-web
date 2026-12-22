"""ace-web tells canopy which errors it has (`canopy_sdk.errors`), signed as the area report is.

Per kind of error: its class, where in the code, how often, the release and a request id.
Never the message, the request or who made it. canopy keeps one record per problem and gives a
new one to the agent responsible for ace-web. On where `CANOPY_REPORT_ERRORS` says so
(production), and silent without canopy's settings or a canopy that takes such reports.
"""
from __future__ import annotations

import re
from contextvars import ContextVar

from canopy_sdk.django import conf, errors
from canopy_sdk.products import ProductClient
from django.conf import settings

#: The path of the request being served, only ever turned into its product area.
current_path: ContextVar[str] = ContextVar("area_path", default="")

#: The shape of the ids ace-web makes. A caller may send `X-Request-ID` with anything in it.
_OWN_REQUEST_ID = re.compile(r"^[0-9a-f]{8}-?(?:[0-9a-f]{4}-?){3}[0-9a-f]{12}$")


def request_id() -> str:
    from apps.common.logging_middleware import _request_id_var

    given = _request_id_var.get()
    return given if _OWN_REQUEST_ID.match(given) else ""


def area() -> str:
    from .manifest import area_for_path

    path = current_path.get()
    return (area_for_path(path) or "") if path else ""


def client() -> ProductClient | None:
    from .canopy_report import _client

    return _client() if conf.is_configured() else None


def install() -> bool:
    if not settings.CANOPY_REPORT_ERRORS:
        return False
    errors.install("ace-web", client=client, release=settings.APP_RELEASE,
                   request_id=request_id, area=area)
    return True
