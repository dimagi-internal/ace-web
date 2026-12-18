"""Time-based simulations API.

    GET /w/{workspace_slug}/simulations[?opp=<slug>]            list (all, or one opp's)
    GET /w/{workspace_slug}/simulations/{sim_id}                simulation + frames + events
    GET /w/{workspace_slug}/simulations/{sim_id}/frames/{n}     one frame's panels
    GET /w/{workspace_slug}/simulations/{sim_id}/files/{file_id}  a capture (Drive proxy)
    GET /w/{workspace_slug}/simulations/{sim_id}/assets/{name}    a stored capture (dev/test)
    POST /w/{workspace_slug}/simulations/{sim_id}/sync          copy Drive → ace-web storage
    POST /w/{workspace_slug}/simulations/{sim_id}/share         create the read-only link
    DELETE /w/{workspace_slug}/simulations/{sim_id}/share       turn the link off

    GET /opps/public/simulations/{token}                        the shared simulation (no auth)
    GET /opps/public/simulations/{token}/assets/{name}          one of ITS captures (no auth)

A synced simulation is read from Postgres, its captures from object storage;
one never synced still reads from Drive.

See docs/architecture/opp-workbench.md § Simulations. Members only
(``resolve_workspace_for_member``), like every other opp read. Tagged
``opps`` so the schemathesis run skips it with the rest of the Drive reads.
"""
from __future__ import annotations

import secrets
from typing import Annotated
from urllib.parse import quote

from django.http import HttpRequest, HttpResponse, JsonResponse
from ninja import Path, Router

from apps.api.auth import session_auth
from apps.api.deps import resolve_workspace_for_member
from apps.api.errors import TYPE_NOT_FOUND, ProblemError
from apps.api.etag import compute_etag, maybe_not_modified
from apps.common.served_files import harden

from . import simulation_store as store
from . import simulations as sims

router = Router(auth=session_auth, tags=["opps"])
#: The read-only share link's reads. No auth: the token in the URL is the
#: secret, and a simulation has one only after a member created it.
public_router = Router(auth=None, tags=["opps-public"])

#: Seconds a shared simulation's payload is cached (absorbs refresh storms,
#: like the public run summary's 60 s). Turning the link off drops it at once.
PUBLIC_CACHE_SECONDS = 60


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
        payload["share_url"] = share_url(row.share_token) if row.share_token else None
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
    # Only a simulation stored in ace-web can be shared: the link serves its stored copy.
    payload["share_url"] = None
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
    a thin schema would silently drop fields (docs/architecture/opp-workbench.md,
    "Rich response shapes over strict Pydantic outputs")."""
    from apps.workspaces.permissions import CONTENT_WRITE, can

    workspace = resolve_workspace_for_member(request, workspace_slug)
    payload = load_simulation(workspace, sim_id, opp=opp)
    if payload is None:
        raise ProblemError(404, "Simulation not found", type_=TYPE_NOT_FOUND)
    # The Share control is drawn only for someone who may use it, on a stored copy.
    payload["can_share"] = (payload.get("storage") == "ace-web"
                            and can(request.user, workspace, CONTENT_WRITE))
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
    harden(response, filename=name)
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
    harden(response, filename=fname)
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


# --- the read-only share link ---------------------------------------------------


def share_url(token: str) -> str:
    """The public page for a share token (``/ace/sims/<token>`` on labs)."""
    from django.conf import settings as dj_settings

    base = (getattr(dj_settings, "ACE_PUBLIC_BASE_URL", "") or "").rstrip("/")
    return f"{base}/sims/{token}"


def _public_cache_key(token: str) -> str:
    return f"sim-public:v1:{token}"


def _stored_for_share(request: HttpRequest, workspace_slug: str, sim_id: str,
                      opp: str | None):
    from apps.api.deps import resolve_workspace_for

    workspace = resolve_workspace_for(request, workspace_slug, "content.write")
    row = store.stored(workspace, sim_id, opp=opp or None)
    if row is None:
        if load_simulation(workspace, sim_id, opp=opp or None) is None:
            raise ProblemError(404, "Simulation not found", type_=TYPE_NOT_FOUND)
        raise ProblemError(
            409, "Store this simulation in ace-web first",
            detail="Only a simulation stored in ace-web can be shared: run its sync, then "
                   "create the link.")
    return row


@router.post("/{sim_id}/share", response={200: dict}, summary="Create a read-only share link")
def create_share_link(
    request: HttpRequest,
    workspace_slug: Annotated[str, Path()],
    sim_id: Annotated[str, Path()],
    opp: str | None = None,
) -> HttpResponse:
    """Make the simulation viewable by anyone with the returned link (screens,
    numbers and links; links into Labs/Connect still need their own access).
    Idempotent: a simulation that already has a link gets the same one back.
    Needs ``content.write``. Nothing is public until a member calls this."""
    from django.utils import timezone

    row = _stored_for_share(request, workspace_slug, sim_id, opp)
    if not row.share_token:
        row.share_token = secrets.token_urlsafe(32)
        row.shared_at = timezone.now()
        row.shared_by = request.user if request.user.is_authenticated else None
        row.save(update_fields=["share_token", "shared_at", "shared_by"])
    return JsonResponse({"url": share_url(row.share_token)})


@router.delete("/{sim_id}/share", response={200: dict}, summary="Turn the share link off")
def revoke_share_link(
    request: HttpRequest,
    workspace_slug: Annotated[str, Path()],
    sim_id: Annotated[str, Path()],
    opp: str | None = None,
) -> HttpResponse:
    """Turn the read-only link off: the old link 404s from now on, exactly like
    one that never existed. Needs ``content.write``."""
    from django.core.cache import cache

    row = _stored_for_share(request, workspace_slug, sim_id, opp)
    if row.share_token:
        cache.delete(_public_cache_key(row.share_token))
        row.share_token = None
        row.shared_at = None
        row.shared_by = None
        row.save(update_fields=["share_token", "shared_at", "shared_by"])
    return JsonResponse({"url": None})


def _shared_row(token: str):
    """The simulation a token shares, or a 404 that reads the same for a token
    that never existed, one turned off, and a malformed one."""
    from .models import Simulation

    row = None
    if token and len(token) <= 64:
        row = Simulation.objects.filter(share_token=token).first()
    if row is None:
        raise ProblemError(404, "Not found", type_=TYPE_NOT_FOUND)
    return row


def _no_drive_proxy(value):
    """Drop any ace-web Drive proxy URL (``/simulations/<id>/files/<file id>``):
    the shared page serves only its own stored captures."""
    if isinstance(value, str):
        return None if ("/simulations/" in value and "/files/" in value) else value
    if isinstance(value, list):
        return [_no_drive_proxy(v) for v in value]
    if isinstance(value, dict):
        return {k: _no_drive_proxy(v) for k, v in value.items()}
    return value


def public_payload(row) -> dict:
    """The viewer payload as the share link serves it: every capture through the
    public asset route (scoped to this simulation), no Drive proxy URLs, no
    Drive folder id, no member-only fields."""
    base = f"{_prefix()}/api/opps/public/simulations/{quote(row.share_token, safe='')}/assets/"
    raw: dict = dict(row.payload or {})
    raw["frames"] = [s.data for s in row.steps.all().order_by("index")]
    resolved = store.resolve_assets(raw, lambda key: f"{base}{quote(key.rsplit('/', 1)[-1])}")
    payload: dict = dict(_no_drive_proxy(resolved))
    for key in ("source_folder_id", "storage", "share_url", "can_share"):
        payload.pop(key, None)
    payload["opp_display_name"] = _opp_display_name(row.workspace, row.opp_slug)
    payload["shared"] = True
    return payload


def _noindex(response: HttpResponse) -> HttpResponse:
    response["X-Robots-Tag"] = "noindex, nofollow"
    return response


@public_router.get("/public/simulations/{token}", response={200: dict},
                   summary="A shared simulation (read-only link, no auth)")
def public_simulation(request: HttpRequest, token: Annotated[str, Path()]) -> HttpResponse:
    """The simulation a member shared with a read-only link: the same viewer
    payload as the members' view, with captures served through the link's own
    asset route. 404 for any token that does not share a simulation now."""
    from django.core.cache import cache

    payload = cache.get(_public_cache_key(token)) if token and len(token) <= 64 else None
    if payload is None:
        row = _shared_row(token)
        payload = public_payload(row)
        cache.set(_public_cache_key(token), payload, PUBLIC_CACHE_SECONDS)
    response = _json(request, payload)
    response["Cache-Control"] = "no-store"
    return _noindex(response)


@public_router.get("/public/simulations/{token}/assets/{name}",
                   summary="A capture of a shared simulation (no auth)")
def public_simulation_asset(
    request: HttpRequest,
    token: Annotated[str, Path()],
    name: Annotated[str, Path()],
) -> HttpResponse:
    """One capture of the shared simulation, and only of it: an asset of any
    other simulation 404s. Images redirect to a signed object-storage URL where
    the store has one; panel JSON (read by the page with fetch) and dev/test
    stores stream the bytes."""
    from django.http import HttpResponseRedirect

    row = _shared_row(token)
    asset = row.assets.filter(key__endswith=f"/{name}").first() if name else None
    if asset is None:
        raise ProblemError(404, "Not found", type_=TYPE_NOT_FOUND)
    direct = None
    if store._ext(asset.key) not in store._SAME_ORIGIN_EXTS:
        direct = store.get_store().url(asset.key)
    if direct:
        response = HttpResponseRedirect(direct)
        # The signed URL expires; never let a cache keep the redirect longer.
        response["Cache-Control"] = "private, max-age=300"
        return _noindex(response)
    body, ctype, fname = store.asset_bytes(row, asset.key)
    response = HttpResponse(body, content_type=ctype)
    response["X-Artifact-Name"] = quote(fname)
    harden(response, filename=fname)
    # Private: a turned-off link must not live on in a shared cache.
    response["Cache-Control"] = "private, max-age=3600"
    return _noindex(response)
