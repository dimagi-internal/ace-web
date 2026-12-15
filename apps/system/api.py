"""Django Ninja v2 router for the system overview surface."""
from __future__ import annotations

from typing import Annotated

from django.conf import settings
from django.http import HttpRequest, HttpResponse
from ninja import Path, Router

from apps.api.auth import session_auth
from apps.api.errors import TYPE_FORBIDDEN, TYPE_NOT_FOUND, ProblemError
from apps.system.manifest import get_skill_products_map

from .schemas import (
    AgentDetailOut,
    AgentSummaryOut,
    RefreshPluginOut,
    SkillDetailOut,
    SkillSummaryOut,
    SystemOverviewOut,
    VersionOut,
)

router = Router(auth=session_auth, tags=["system"])


def _require_internal(request: HttpRequest) -> None:
    """The system surface describes and operates ACE itself — Dimagi only.
    `/version` and `/skill-products` stay open: the workbench reads them for
    every member, outside reviewers included."""
    from apps.auth.login_gate import is_internal

    if not is_internal(request.user):
        raise ProblemError(403, "Dimagi staff only", type_=TYPE_FORBIDDEN)


def _plugin_path() -> str:
    return getattr(settings, "ACE_PLUGIN_PATH", "")


# ---------------------------------------------------------------------------
# GET /system/overview
# ---------------------------------------------------------------------------


def get_system_overview() -> dict:
    from apps.system.reader import load_system_overview
    from apps.system.version import check_version

    path = _plugin_path()
    data = load_system_overview(path)
    version = check_version(path)
    data["plugin_version"] = version["plugin_version"]
    data["remote_version"] = version["remote_version"]
    data["update_available"] = version["update_available"]
    return data


@router.get(
    "/overview",
    response={200: SystemOverviewOut},
    summary="Full system overview",
)
def overview(request: HttpRequest) -> HttpResponse:
    _require_internal(request)
    from django.http import JsonResponse

    data = get_system_overview()
    payload = SystemOverviewOut.model_validate(data).model_dump(mode="json")
    return JsonResponse(payload)


# ---------------------------------------------------------------------------
# GET /system/skills
# ---------------------------------------------------------------------------


def get_skills_list() -> list[dict]:
    from apps.system.reader import load_system_overview

    data = load_system_overview(_plugin_path())
    return data.get("skills", [])


@router.get(
    "/skills",
    response={200: list[SkillSummaryOut]},
    summary="List skills",
)
def list_skills(request: HttpRequest) -> HttpResponse:
    _require_internal(request)
    from django.http import JsonResponse

    skills = get_skills_list()
    payload = [SkillSummaryOut.model_validate(s).model_dump(mode="json") for s in skills]
    return JsonResponse(payload, safe=False)


# ---------------------------------------------------------------------------
# GET /system/skills/{name}
# ---------------------------------------------------------------------------


def get_skill_detail(name: str) -> dict | None:
    from apps.system.reader import load_skill_detail

    return load_skill_detail(_plugin_path(), name)


@router.get(
    "/skills/{name}",
    response={200: SkillDetailOut},
    summary="Skill detail",
)
def skill_detail(
    request: HttpRequest,
    name: Annotated[str, Path()],
) -> HttpResponse:
    _require_internal(request)
    from django.http import JsonResponse

    detail = get_skill_detail(name)
    if detail is None:
        raise ProblemError(404, f"Skill {name!r} not found", type_=TYPE_NOT_FOUND)
    payload = SkillDetailOut.model_validate(detail).model_dump(mode="json")
    return JsonResponse(payload)


# ---------------------------------------------------------------------------
# GET /system/agents
# ---------------------------------------------------------------------------


def get_agents_list() -> list[dict]:
    from apps.system.reader import load_system_overview

    data = load_system_overview(_plugin_path())
    return data.get("agents", [])


@router.get(
    "/agents",
    response={200: list[AgentSummaryOut]},
    summary="List agents",
)
def list_agents(request: HttpRequest) -> HttpResponse:
    _require_internal(request)
    from django.http import JsonResponse

    agents = get_agents_list()
    payload = [AgentSummaryOut.model_validate(a).model_dump(mode="json") for a in agents]
    return JsonResponse(payload, safe=False)


# ---------------------------------------------------------------------------
# GET /system/agents/{name}
# ---------------------------------------------------------------------------


def get_agent_detail(name: str) -> dict | None:
    from apps.system.reader import load_agent_detail

    return load_agent_detail(_plugin_path(), name)


@router.get(
    "/agents/{name}",
    response={200: AgentDetailOut},
    summary="Agent detail",
)
def agent_detail(
    request: HttpRequest,
    name: Annotated[str, Path()],
) -> HttpResponse:
    _require_internal(request)
    from django.http import JsonResponse

    detail = get_agent_detail(name)
    if detail is None:
        raise ProblemError(404, f"Agent {name!r} not found", type_=TYPE_NOT_FOUND)
    payload = AgentDetailOut.model_validate(detail).model_dump(mode="json")
    return JsonResponse(payload)


# ---------------------------------------------------------------------------
# GET /system/version
# ---------------------------------------------------------------------------


def get_version_info() -> dict:
    from apps.system.health import env_inject_health
    from apps.system.version import check_version

    data = check_version(_plugin_path())
    # Operational health block (ace-web#636) — surfaced here because the
    # iterate loop / doctor already poll this endpoint.
    data["env_inject"] = env_inject_health()
    return data


@router.get(
    "/version",
    response={200: VersionOut},
    summary="Plugin version check",
)
def version(request: HttpRequest) -> HttpResponse:
    from django.http import JsonResponse

    data = get_version_info()
    payload = VersionOut.model_validate(data).model_dump(mode="json")
    return JsonResponse(payload)


# ---------------------------------------------------------------------------
# POST /system/refresh-plugin
# ---------------------------------------------------------------------------


def run_plugin_refresh() -> dict:
    """Re-run ``scripts/refresh-ace-plugin.sh`` on this task; report the delta.

    Lets the ``/ace:iterate`` control pull a just-merged ACE plugin fix into the
    running task WITHOUT an image rebuild (the script shallow-clones latest main
    and swaps the plugin cache when VERSION differs; see PR #582). The labs ECS
    service runs a single task (``--desired-count 1``), so the receiving task is
    the runner and a subsequent ``GET /system/version`` poll observes
    ``version_after`` deterministically.

    The script is fail-safe (leaves the baked plugin in place on any error and
    exits 0) and honors the ``ACE_PLUGIN_AUTO_UPDATE`` kill-switch itself, so
    this never raises on a refresh miss — it reports ``refreshed=False``.

    The monkeypatch target in contract tests is this module-level function.
    """
    import subprocess

    from apps.system.version import check_version

    plugin_path = _plugin_path()
    before = check_version(plugin_path).get("plugin_version")

    script = settings.BASE_DIR / "scripts" / "refresh-ace-plugin.sh"
    if not script.is_file():
        return {
            "ran": False,
            "refreshed": False,
            "version_before": before,
            "version_after": before,
            "detail": f"refresh script not found at {script}",
        }

    try:
        proc = subprocess.run(
            ["bash", str(script)],
            capture_output=True,
            text=True,
            timeout=300,
        )
        detail = (proc.stdout or proc.stderr or "").strip()[-500:]
    except subprocess.TimeoutExpired:
        return {
            "ran": True,
            "refreshed": False,
            "version_before": before,
            "version_after": before,
            "detail": "refresh script timed out after 300s",
        }

    after = check_version(plugin_path).get("plugin_version")
    return {
        "ran": True,
        "refreshed": after is not None and after != before,
        "version_before": before,
        "version_after": after,
        "detail": detail,
    }


@router.post(
    "/refresh-plugin",
    response={200: RefreshPluginOut},
    summary="Refresh the vendored ACE plugin to latest main (no image rebuild)",
)
def refresh_plugin(request: HttpRequest) -> HttpResponse:
    _require_internal(request)
    from django.http import JsonResponse

    data = run_plugin_refresh()
    payload = RefreshPluginOut.model_validate(data).model_dump(mode="json")
    return JsonResponse(payload)


# ---------------------------------------------------------------------------
# GET /system/skill-products
# ---------------------------------------------------------------------------


@router.get(
    "/skill-products",
    summary="Skill -> product paths map",
    description=(
        "Returns {skill_slug: [artifact_path, ...]} derived from the ACE "
        "plugin's artifact-manifest.ts. Used by the in-app decisions editor "
        "to show which files a forked re-run will regenerate."
    ),
)
def skill_products(request: HttpRequest) -> dict[str, list[str]]:
    return get_skill_products_map()
