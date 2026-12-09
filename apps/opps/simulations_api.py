"""Time-based simulations API.

    GET /w/{workspace_slug}/simulations[?opp=<slug>]            list (all, or one opp's)
    GET /w/{workspace_slug}/simulations/{sim_id}                simulation + frames + events
    GET /w/{workspace_slug}/simulations/{sim_id}/frames/{n}     one frame's panels
    GET /w/{workspace_slug}/simulations/{sim_id}/files/{file_id}  a capture (Drive proxy)
    GET /w/{workspace_slug}/simulations/{sim_id}/assets/{name}    a stored capture (dev/test)
    POST /w/{workspace_slug}/simulations/{sim_id}/sync          copy Drive → ace-web storage

A synced simulation (docs/specs/2026-12-09-simulation-first-class-storage.md)
is read from Postgres, its captures from object storage; one never synced still
reads from Drive.

Spec: docs/specs/2026-12-08-time-based-simulation-design.md. Members only
(``resolve_workspace_for_member``), like every other opp read. Tagged
``opps`` so the schemathesis run skips it with the rest of the Drive reads.
"""
from __future__ import annotations

from typing import Annotated
from urllib.parse import quote

from django.http import HttpRequest, HttpResponse, JsonResponse
from ninja import Path, Router

from apps.api.auth import session_auth
from apps.api.deps import resolve_workspace_for_member
from apps.api.errors import TYPE_NOT_FOUND, ProblemError
from apps.api.etag import compute_etag, maybe_not_modified

from . import simulation_store as store
from . import simulations as sims

router = Router(auth=session_auth, tags=["opps"])


def _drive(workspace, *, fresh: bool = False):
    """(drive client, ACE root id), or a 404 when Drive isn't set up. ``fresh``
    bypasses the read cache (a sync must see the latest modified times)."""
    from apps.opps import access
    from apps.opps.drive_cache import CachedDriveClient
    from apps.opps.drive_client import get_drive_client
    from apps.service_accounts.exceptions import ServiceAccountNotFound

    root = access.resolve_ace_root_folder_id(workspace)
    if not root:
        raise ProblemError(404, "This workspace has no Drive folder", type_=TYPE_NOT_FOUND)
    try:
        inner = get_drive_client(workspace=workspace)
    except ServiceAccountNotFound as exc:
        raise ProblemError(404, "Drive is not configured", type_=TYPE_NOT_FOUND,
                           detail=str(exc)) from exc
    return CachedDriveClient(inner, bypass=fresh), root


def list_simulation_cards(workspace, opp: str | None = None) -> list[dict]:
    """Stored simulations; Drive only when none have been synced for this scope."""
    stored_cards = store.list_stored(workspace, opp=opp)
    if stored_cards:
        return stored_cards
    drive, root = _drive(workspace)
    return sims.list_simulations(drive, root, opp=opp)


def _opp_display_name(workspace, opp_slug: str) -> str | None:
    """The opp's display name from its OppWorkspace row (cheap; no Drive read),
    or None when the opp has no row."""
    from apps.opps.models import OppWorkspace

    return (OppWorkspace.objects.filter(workspace=workspace, slug=opp_slug)
            .values_list("display_name", flat=True).first()) or None


def _prefix() -> str:
    from django.conf import settings as dj_settings

    return (getattr(dj_settings, "FORCE_SCRIPT_NAME", "") or "").rstrip("/")


def load_simulation(workspace, sim_id: str, opp: str | None = None) -> dict | None:
    """The viewer payload, or None: from storage when synced, else Drive."""
    row = store.stored(workspace, sim_id, opp=opp)
    if row is not None:
        base = f"{_prefix()}/api/w/{workspace.slug}/simulations/{quote(sim_id)}/assets/"
        suffix = f"?opp={quote(row.opp_slug)}"
        payload = store.build_payload(
            row, lambda key: f"{base}{quote(key.rsplit('/', 1)[-1])}{suffix}")
        payload["opp_display_name"] = _opp_display_name(workspace, payload.get("opp") or "")
        payload["storage"] = "ace-web"
        return payload
    drive, root = _drive(workspace)
    try:
        sim = sims.find_simulation(drive, root, sim_id, opp=opp)
        from django.conf import settings as dj_settings

        prefix = (getattr(dj_settings, "FORCE_SCRIPT_NAME", "") or "").rstrip("/")
        base = f"{prefix}/api/w/{workspace.slug}/simulations/{quote(sim_id)}/files/"
        suffix = f"?opp={quote(sim.opp_slug)}"
        payload = sims.build_simulation(drive, sim, lambda fid: f"{base}{quote(fid)}{suffix}")
    except sims.SimulationNotFound:
        return None
    payload["opp_display_name"] = _opp_display_name(workspace, payload["opp"])
    payload["storage"] = "drive"
    return payload


def load_simulation_file(workspace, sim_id: str, file_id: str, opp: str | None = None):
    drive, root = _drive(workspace)
    sim = sims.find_simulation(drive, root, sim_id, opp=opp)
    return sims.file_bytes(drive, sim, file_id)


def _json(request: HttpRequest, payload) -> HttpResponse:
    etag = compute_etag(payload)
    not_modified = maybe_not_modified(request, etag)
    if not_modified is not None:
        return not_modified
    response = JsonResponse(payload, safe=False)
    response["ETag"] = etag
    return response


@router.get("", response={200: dict}, summary="List simulations")
def list_simulations(
    request: HttpRequest,
    workspace_slug: Annotated[str, Path()],
    opp: str | None = None,
) -> HttpResponse:
    """Every simulation in the workspace's Drive, newest first. ``?opp=<slug>``
    narrows to one opp's (the opp page's Simulations list)."""
    workspace = resolve_workspace_for_member(request, workspace_slug)
    return _json(request, {"simulations": list_simulation_cards(workspace, opp=opp or None)})


@router.get("/{sim_id}", response={200: dict}, summary="One simulation")
def get_simulation(
    request: HttpRequest,
    workspace_slug: Annotated[str, Path()],
    sim_id: Annotated[str, Path()],
    opp: str | None = None,
) -> HttpResponse:
    """A simulation with every frame's panels and the event log.

    ``response={200: dict}``: the panel shape is read from Drive YAML and
    a thin schema would silently drop fields (CLAUDE.md § Rich response
    shapes over strict Pydantic outputs)."""
    workspace = resolve_workspace_for_member(request, workspace_slug)
    payload = load_simulation(workspace, sim_id, opp=opp)
    if payload is None:
        raise ProblemError(404, "Simulation not found", type_=TYPE_NOT_FOUND)
    return _json(request, payload)


@router.get("/{sim_id}/frames/{n}", response={200: dict}, summary="One simulation frame")
def get_simulation_frame(
    request: HttpRequest,
    workspace_slug: Annotated[str, Path()],
    sim_id: Annotated[str, Path()],
    n: Annotated[int, Path()],
    opp: str | None = None,
) -> HttpResponse:
    workspace = resolve_workspace_for_member(request, workspace_slug)
    payload = load_simulation(workspace, sim_id, opp=opp)
    if payload is None or not (0 <= n < len(payload["frames"])):
        raise ProblemError(404, "Frame not found", type_=TYPE_NOT_FOUND)
    frame = dict(payload["frames"][n])
    frame["events"] = [e for e in payload["events"] if e["frame_index"] == n]
    return _json(request, frame)


@router.get("/{sim_id}/files/{file_id}", summary="A simulation capture")
def get_simulation_file(
    request: HttpRequest,
    workspace_slug: Annotated[str, Path()],
    sim_id: Annotated[str, Path()],
    file_id: Annotated[str, Path()],
    opp: str | None = None,
) -> HttpResponse:
    """A file inside the simulation's own folder (captures, panel JSON).
    Ids outside it 404 — the folder listing is the authorization boundary."""
    workspace = resolve_workspace_for_member(request, workspace_slug)
    try:
        body, ctype, name = load_simulation_file(workspace, sim_id, file_id, opp=opp)
    except sims.SimulationNotFound as exc:
        raise ProblemError(404, "File not found in this simulation",
                           type_=TYPE_NOT_FOUND) from exc
    response = HttpResponse(body, content_type=ctype)
    response["X-Artifact-Name"] = quote(name)
    # Captures are frozen once written; a re-capture gets a new file id.
    response["Cache-Control"] = "private, max-age=3600"
    return response


@router.get("/{sim_id}/assets/{name}", summary="A stored simulation capture")
def get_simulation_asset(
    request: HttpRequest,
    workspace_slug: Annotated[str, Path()],
    sim_id: Annotated[str, Path()],
    name: Annotated[str, Path()],
    opp: str | None = None,
) -> HttpResponse:
    """A capture held in ace-web storage, for stores without direct URLs
    (dev/test). Only assets recorded against THIS simulation resolve."""
    workspace = resolve_workspace_for_member(request, workspace_slug)
    row = store.stored(workspace, sim_id, opp=opp)
    asset = row.assets.filter(key__endswith=f"/{name}").first() if row else None
    if asset is None:
        raise ProblemError(404, "File not found in this simulation", type_=TYPE_NOT_FOUND)
    body, ctype, fname = store.asset_bytes(row, asset.key)
    response = HttpResponse(body, content_type=ctype)
    response["X-Artifact-Name"] = quote(fname)
    response["Cache-Control"] = "private, max-age=31536000, immutable"
    return response


@router.post("/{sim_id}/sync", response={200: dict}, summary="Store a simulation in ace-web")
def sync_simulation(
    request: HttpRequest,
    workspace_slug: Annotated[str, Path()],
    sim_id: Annotated[str, Path()],
    opp: str | None = None,
) -> HttpResponse:
    """Copy the simulation ACE wrote to Drive into ace-web's own storage
    (Postgres + object storage). Idempotent; re-run after every capture.
    Needs ``content.write`` in the workspace."""
    from apps.api.deps import resolve_workspace_for

    workspace = resolve_workspace_for(request, workspace_slug, "content.write")
    drive, root = _drive(workspace, fresh=True)
    try:
        row, report = store.sync_from_drive(workspace, drive, root, sim_id, opp=opp or None)
    except sims.SimulationNotFound as exc:
        raise ProblemError(404, "Simulation not found", type_=TYPE_NOT_FOUND) from exc
    return JsonResponse({"id": row.sim_id, "opp": row.opp_slug, **report})
