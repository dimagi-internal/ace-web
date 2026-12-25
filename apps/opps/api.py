"""Django Ninja v2 router for the opps Workbench surface."""
from __future__ import annotations

import datetime as dt
import logging
from typing import Annotated, NamedTuple

from django.http import HttpRequest, HttpResponse, JsonResponse
from ninja import Path, Query, Router

from apps.api.auth import session_auth
from apps.api.deps import require_write_global, resolve_workspace_for, resolve_workspace_for_member
from apps.api.errors import (
    TYPE_AUTH,
    TYPE_CONFLICT,
    TYPE_FORBIDDEN,
    TYPE_NOT_FOUND,
    TYPE_UPSTREAM,
    TYPE_VALIDATION,
    ProblemError,
)
from apps.api.etag import compute_etag, maybe_not_modified
from apps.workspaces import permissions as perms

from . import archive
from .schemas import (
    DecisionEditIn,
    DecisionEditOut,
    DecisionOverridesSaveIn,
    DecisionReactionIn,
    DecisionReactionOut,
    ForkProgress,
    GateDecisionIn,
    GateOut,
    LibraryBuildOut,
    LibraryProgramIn,
    LibraryRunIn,
    OppCardOut,
    OppCreateIn,
    OppForkIn,
    OppForkOut,
    OppHealthOut,
    OppPatchIn,
    ScorecardOut,
    SeededRunIn,
    SeededRunOut,
    StepArtifactOut,
    StepSnapshotOut,
)

log = logging.getLogger(__name__)

router = Router(auth=session_auth, tags=["opps"])

_EPOCH = dt.datetime(1970, 1, 1, tzinfo=dt.UTC)


def list_opp_cards(workspace) -> list[dict]:
    """Return a list of dicts shaped for OppCardOut from the workspace's Drive root.

    Wraps the Drive-reading machinery in apps/opps/sync.py and
    apps/opps/views._opp_list_impl. The monkeypatch target in contract
    tests is this module-level function.

    Field mapping from OppCard / OppManifest to OppCardOut:
      title        <- card.opp.display_name
      current_phase <- card.current_phase (unchanged)
      current_skill <- card.current_step
      run_count    <- card.run_count
      last_run_id  <- card.opp.current_run_id
      updated_at   <- card.last_activity_at (ISO-8601 string) or None.
                     Pre-2026-05-20 this used to fall back to Unix epoch
                     (1970-01-01) which the frontend then rendered as
                     "last 12/31/1969" on opp cards with no completed runs.
                     See #466 for the bug + fix; the frontend OppCard guards
                     on truthy `last_activity_at` so None renders nothing.

    ``[]`` means the root was read and holds no opps. A root that could not be
    read raises ``DriveUnreadable``; an opp that could not be read stays on the
    list with ``status: "error"``.
    """
    from apps.opps import access, drive_health, snapshot_cache
    from apps.opps.drive_client import DriveUnreadable
    from apps.opps.sync import load_opp_card
    from apps.opps.touched_tracker import TouchedFileTracker

    ace_folder_id = access.resolve_ace_root_folder_id(workspace)
    if ace_folder_id is None:
        return []

    client = drive_health.reading_client(workspace)
    root_children = client.list_files(ace_folder_id)

    # Compute phase/skill display indices once per request — they're
    # plugin-derived and shared across all cards. Used below to enrich
    # each card's runs_summary so the Opps-list phase-chip strip can
    # render "P{ordinal}" without per-card fan-out (#512).
    phase_meta = _phase_display_index()
    skill_phase_index = _skill_display_index()
    archived_by_opp = archive.archived_map(workspace)

    out: list[dict] = []
    failures = 0
    in_a_row = 0

    def _unreadable(slug: str, exc: Exception) -> None:
        nonlocal failures, in_a_row
        failures += 1
        in_a_row += isinstance(exc, DriveUnreadable)
        log.warning("list_opp_cards: could not read %r: %s", slug, exc)
        if in_a_row >= _GIVE_UP_AFTER:
            # Drive is down, not one opp: stop, rather than time out on each.
            raise DriveUnreadable(f"{in_a_row} opps in a row") from exc
        out.append(_unreadable_card(slug))

    for child in root_children:
        if child.mime_type != "application/vnd.google-apps.folder":
            continue
        try:
            opp_children = client.list_files(child.id)
        except DriveUnreadable as exc:
            _unreadable(child.name, exc)
            continue
        names = {f.name for f in opp_children}
        if not (
            "idea.md" in names
            or "run_state.yaml" in names
            or "opp.yaml" in names
            or "runs" in names
        ):
            continue

        card = snapshot_cache.get_card(workspace.pk, child.name)
        incomplete = False
        if card is None:
            try:
                cold_client = snapshot_cache.cold_load_client(client)
                with TouchedFileTracker() as tracker:
                    tracker.record(child.id, child.modified_time)
                    for f in opp_children:
                        tracker.record(f.id, f.modified_time)
                    card = load_opp_card(cold_client, opp_folder=child, opp_children=opp_children)
                access.overlay_workspace_display_name(card.opp, child.name, workspace=workspace)
                incomplete = bool(cold_client.read_failures)
                if not incomplete:
                    snapshot_cache.set_card(
                        workspace_id=workspace.pk,
                        slug=child.name,
                        card=card,
                        file_ids=tracker.file_ids,
                    )
            except Exception as exc:  # noqa: BLE001
                _unreadable(child.name, exc)
                continue
        else:
            access.overlay_workspace_display_name(card.opp, child.name, workspace=workspace)
            # #510 / #511: NO card-level freshness overlays. The list view
            # renders N cards per request; per-card Drive listings fan out
            # to N parallel calls and block page render on the slowest
            # (observed 8-12s at N=5). card.run_count falls back to the
            # cached value, which the Drive Changes API keeps roughly fresh
            # for normal use. See apps/opps/freshness_overlays.CARD_OVERLAYS.
        in_a_row = 0
        failures += incomplete

        # Normalise last_activity_at (Drive ISO-8601 string) to a datetime.
        # When the opp has no completed run, raw_ts is None — pass that
        # through as None instead of falling back to the Unix epoch, which
        # the frontend would otherwise render as "last 12/31/1969". (#466)
        raw_ts = card.last_activity_at
        hidden = archived_by_opp.get(child.name, set())
        card_runs = [
            r for r in (getattr(card, "runs_summary", None) or [])
            if r.run_id not in hidden
        ]
        card_run_count = card.run_count - (
            len(getattr(card, "runs_summary", None) or []) - len(card_runs)
        )
        updated_at: dt.datetime | None
        if raw_ts:
            try:
                updated_at = dt.datetime.fromisoformat(
                    raw_ts.replace("Z", "+00:00") if raw_ts.endswith("Z") else raw_ts
                )
            except ValueError:
                updated_at = None
        else:
            updated_at = None

        # Produce the FULL legacy OppCard shape the frontend expects
        # (display_name, tags, labels, eval_score, etc.) — see
        # apps/opps/serializers.py::serialize_opp_card.
        from apps.opps.serializers import serialize_opp_card
        rich = serialize_opp_card(
            card.opp,
            card.current_run if hasattr(card, "current_run") else None,
        )
        # Add fields the lighter v2 OppCardOut consumers also use.
        rich["title"] = card.opp.display_name
        rich["current_phase"] = card.current_phase
        rich["current_step"] = card.current_step
        rich["current_skill"] = card.current_step
        rich["run_count"] = card_run_count
        rich["last_run_id"] = card.opp.current_run_id
        rich["updated_at"] = updated_at
        rich["last_activity_at"] = raw_ts
        rich["runs_summary"] = _serialize_card_runs_summary(
            card_runs,
            phase_meta=phase_meta,
            skill_phase_index=skill_phase_index,
        )
        if incomplete:
            rich["status"] = "error"
        out.append(rich)

    if failures:
        log.error("list_opp_cards: %d of %d opps could not be read for workspace %s",
                  failures, len(out), workspace.slug)
    return out


#: Opps that may fail one after another before the list says Drive is down.
_GIVE_UP_AFTER = 3


def _unreadable_card(slug: str) -> dict:
    """The row of an opp we know exists and could not read: its name, and
    ``status: "error"`` ("Couldn't load"), never a missing row."""
    from apps.opps.parsers import OppManifest
    from apps.opps.serializers import serialize_opp_card

    rich = serialize_opp_card(
        OppManifest(slug=slug, display_name=slug, created_at=None, created_by=None,
                    labels=[], current_run_id=""),
        None,
    )
    return {
        **rich,
        "status": "error",
        "title": slug,
        "current_skill": None,
        "run_count": 0,
        "last_run_id": None,
        "updated_at": None,
        "last_activity_at": None,
        "runs_summary": [],
    }


# Registered before ``/{slug}`` so "archived-runs" is not read as an opp slug.
@router.get(
    "/archived-runs",
    response={200: dict},
    summary="List archived runs in workspace",
)
def list_archived_runs(
    request: HttpRequest,
    workspace_slug: Annotated[str, Path()],
) -> HttpResponse:
    workspace = resolve_workspace_for_member(request, workspace_slug)
    return JsonResponse({"items": archive.list_archived(workspace)})


@router.get(
    "",
    response={200: dict},
    summary="List opps in workspace",
    openapi_extra={"x-mcp-expose": True},
)
def list_opps(
    request: HttpRequest,
    workspace_slug: Annotated[str, Path()],
    offset: int = 0,
    limit: int = 100,
) -> HttpResponse:
    """Return the full legacy OppCard shape (display_name, tags, labels,
    eval_score, etc.) the frontend expects. We bypass OppCardOut's strict
    Pydantic schema and return the rich dict directly — the v2 minimal
    schema was a Phase 1 over-simplification."""
    workspace = resolve_workspace_for_member(request, workspace_slug)
    cards = list_opp_cards(workspace)
    items = list(cards[offset:offset + limit])
    return JsonResponse({
        "items": items,
        "total": len(cards),
        "offset": offset,
        "limit": limit,
    })


# ---------------------------------------------------------------------------
# Task 2.1.3 helpers — snapshot load
# ---------------------------------------------------------------------------


def _hide_archived_runs(workspace, slug: str, result: dict) -> dict:
    """Drop archived runs from ``result["runs"]`` and say which ones were hidden.

    Applied AFTER the snapshot cache, never inside it: the cache is shared
    across requests and archiving must show up on the next read without
    rebuilding it from Drive. ``archived_run_ids`` lets the page tell that the
    run it was opened on (a deep link still works) is an archived one.
    """
    hidden = archive.archived_ids(workspace, slug)
    result["archived_run_ids"] = sorted(hidden)
    if hidden and result.get("runs"):
        result["runs"] = [r for r in result["runs"] if r.get("run_id") not in hidden]
    return result


def load_rich_opp_snapshot(
    workspace, slug: str, *, run_id: str | None = None, refresh: bool = False,
) -> dict | None:
    """Like load_opp_snapshot but returns the full legacy serializer shape
    (opp + current_run with steps + decisions + phases + pdd_body) the
    frontend's OppSnapshot type expects.

    ``refresh`` drops the cached snapshot first, so this read rebuilds it
    from Drive — for a caller that knows the run moved in a way the changes
    feed could not attribute.

    Returns None when the opp slug doesn't exist in Drive; raises
    ``DriveUnreadable`` when we could not find out. ``drive_incomplete`` is
    true when parts of the run could not be read: what is missing from the
    payload is then unknown, not absent, and nothing was cached.
    """
    from apps.opps import access, drive_changes, drive_health, snapshot_cache
    from apps.opps.serializers import serialize_opp_snapshot
    from apps.opps.sync import load_opp
    from apps.opps.touched_tracker import TouchedFileTracker

    ace_folder_id = access.resolve_ace_root_folder_id(workspace)
    if ace_folder_id is None:
        return None
    client = drive_health.reading_client(workspace)
    changed = drive_changes.observe(workspace, client)
    if changed:
        snapshot_cache.invalidate(changed)
    if refresh:
        snapshot_cache.drop(workspace_id=workspace.pk, slug=slug, run_id=run_id)
    cached = snapshot_cache.get(workspace_id=workspace.pk, slug=slug, run_id=run_id)
    if cached is not None:
        access.overlay_workspace_display_name(cached.opp, slug, workspace=workspace)
        # #484 / #495: cache-hit path must still detect Drive listings that
        # grew externally (Changes API doesn't reliably report parent-folder
        # modifications when children are added). The registry refreshes each
        # listing-derived field on every cache hit. See
        # apps/opps/freshness_overlays.py.
        from apps.opps.freshness_overlays import (
            OverlayContext,
            apply_freshness_overlays,
        )
        apply_freshness_overlays(
            cached, client,
            context=OverlayContext(ace_folder_id=ace_folder_id, slug=slug),
        )
        result = serialize_opp_snapshot(cached)
        # Inject multi-player pending edits from Redis shared buffer
        from apps.opps.decisions_buffer import get_edits
        run_id_for_edits = run_id or (result.get("current_run") or {}).get("run_id", "")
        result["pending_edits"] = get_edits(workspace.pk, slug, run_id_for_edits)
        # Durable overrides from inputs/decision-overrides.yaml — kept
        # fresh by the saved_overrides overlay above (#673 PR 2).
        result["saved_overrides"] = getattr(cached, "saved_overrides", {}) or {}
        result["drive_incomplete"] = False  # only whole snapshots are cached
        return _hide_archived_runs(workspace, slug, result)
    bypass_client = snapshot_cache.cold_load_client(client)
    try:
        with TouchedFileTracker() as tracker:
            snap = load_opp(bypass_client, ace_folder_id=ace_folder_id, slug=slug, run_id=run_id)
            # Read inputs/decision-overrides.yaml inside the tracker so
            # the file id lands in the snapshot's tracked set — content
            # edits to it then invalidate this cache entry normally.
            # First-creation freshness is the overlay's job (#673 PR 2).
            from apps.opps.decision_overrides import fetch_saved_overrides
            try:
                snap.saved_overrides = fetch_saved_overrides(
                    bypass_client, opp_folder_id=snap.opp_folder_id,
                )
            except Exception as exc:  # noqa: BLE001
                log.warning("load_rich_opp_snapshot: saved-overrides read failed: %s", exc)
                snap.saved_overrides = {}
    except FileNotFoundError:
        return None
    access.overlay_workspace_display_name(snap.opp, slug, workspace=workspace)
    incomplete = drive_health.note_partial(f"opp {slug}", bypass_client)
    if not incomplete:
        snapshot_cache.set(
            workspace_id=workspace.pk, slug=slug, run_id=run_id,
            snap=snap, file_ids=tracker.file_ids,
        )
    result = serialize_opp_snapshot(snap)
    # Inject multi-player pending edits from Redis shared buffer
    from apps.opps.decisions_buffer import get_edits
    run_id_for_edits = run_id or (result.get("current_run") or {}).get("run_id", "")
    result["pending_edits"] = get_edits(workspace.pk, slug, run_id_for_edits)
    result["saved_overrides"] = snap.saved_overrides or {}
    result["drive_incomplete"] = incomplete
    return _hide_archived_runs(workspace, slug, result)


def load_opp_snapshot(workspace, slug: str, *, run_id: str | None = None) -> dict | None:
    """Load an OppSnapshot from Drive + cache and map it to an OppSnapshotOut-compatible dict.

    Wraps the existing workbench read path (snapshot_cache + load_opp).
    Returns None when the opp slug doesn't exist in Drive.

    The monkeypatch target in contract tests is this module-level function.

    Field mapping (OppSnapshot dataclass → OppSnapshotOut schema):
      slug           <- snap.opp.slug
      title          <- snap.opp.display_name
      runs           <- snap.runs_summary → list[OppRunOut]
      active_run_id  <- snap.current_run.run_id
      steps          <- snap.current_run.steps → list[StepSnapshotOut]
      pending_gates  <- []  (gates are step-level; top-level list not needed for v2)
      scorecard      <- None (scorecard is a separate endpoint in the legacy API)
      updated_at     <- latest step completed_at or epoch fallback
    """
    from apps.opps import access, drive_changes, drive_health, snapshot_cache
    from apps.opps.sync import load_opp
    from apps.opps.touched_tracker import TouchedFileTracker

    ace_folder_id = access.resolve_ace_root_folder_id(workspace)
    if ace_folder_id is None:
        return None

    client = drive_health.reading_client(workspace)

    # Invalidate stale cache entries via Drive Changes API.
    changed = drive_changes.observe(workspace, client)
    if changed:
        snapshot_cache.invalidate(changed)

    # Fast path: use cached snapshot.
    cached = snapshot_cache.get(workspace_id=workspace.pk, slug=slug, run_id=run_id)
    if cached is not None:
        access.overlay_workspace_display_name(cached.opp, slug, workspace=workspace)
        # #484 / #495: refresh listing-derived fields on cache hit — see
        # apps/opps/freshness_overlays.py.
        from apps.opps.freshness_overlays import (
            OverlayContext,
            apply_freshness_overlays,
        )
        apply_freshness_overlays(
            cached, client,
            context=OverlayContext(ace_folder_id=ace_folder_id, slug=slug),
        )
        return _snapshot_to_dict(cached)

    # Cold load.
    bypass_client = snapshot_cache.cold_load_client(client)
    try:
        with TouchedFileTracker() as tracker:
            snap = load_opp(bypass_client, ace_folder_id=ace_folder_id, slug=slug, run_id=run_id)
    except FileNotFoundError:
        return None
    access.overlay_workspace_display_name(snap.opp, slug, workspace=workspace)
    incomplete = drive_health.note_partial(f"opp {slug}", bypass_client)
    if not incomplete:
        snapshot_cache.set(
            workspace_id=workspace.pk, slug=slug, run_id=run_id,
            snap=snap, file_ids=tracker.file_ids,
        )
    return _snapshot_to_dict(snap)


def _snapshot_to_dict(snap) -> dict:
    """Map an OppSnapshot dataclass to a dict compatible with OppSnapshotOut.

    Kept deliberately minimal: only the fields declared in OppSnapshotOut.
    """
    import datetime as _dt

    # Build runs list from runs_summary (lightweight per-run metadata).
    runs: list[dict] = []
    for r in getattr(snap, "runs_summary", None) or []:
        raw_started = r.last_actor_at  # best proxy for run start time
        started_at: _dt.datetime
        if isinstance(raw_started, _dt.datetime):
            started_at = raw_started
        elif isinstance(raw_started, str) and raw_started:
            try:
                started_at = _dt.datetime.fromisoformat(
                    raw_started.replace("Z", "+00:00")
                )
            except ValueError:
                started_at = _EPOCH
        else:
            started_at = _EPOCH
        runs.append({
            "run_id": r.run_id,
            "label": r.run_id,
            "started_at": started_at,
            "finished_at": None,
            "is_active": (r.run_id == (snap.current_run.run_id if snap.current_run else None)),
            "scorecard": None,
        })

    # If runs_summary is empty, synthesise a single entry from current_run.
    if not runs and snap.current_run is not None:
        runs = [{
            "run_id": snap.current_run.run_id,
            "label": snap.current_run.run_id,
            "started_at": _EPOCH,
            "finished_at": None,
            "is_active": True,
            "scorecard": None,
        }]

    active_run_id = snap.current_run.run_id if snap.current_run else None

    # Build steps list from current_run.steps (StepSnapshot dataclass).
    from apps.opps.serializers import serialize_judge

    steps: list[dict] = []
    if snap.current_run is not None:
        for s in snap.current_run.steps:
            steps.append({
                "skill": s.step.skill_name,
                "phase": s.step.phase or "",
                "status": s.step.status or "pending",
                "artifact_count": len(s.artifacts),
                "artifacts": [
                    {
                        "id": a.drive_file_id,
                        "name": a.name,
                        "mime_type": a.mime_type or "text/plain",
                        "size_bytes": a.size_bytes,
                        "url": a.drive_web_link,
                        "is_text": (
                            (a.mime_type or "").startswith("text/")
                            or a.name.endswith(".md")
                        ),
                        "preview": None,
                    }
                    for a in s.artifacts
                ],
                # `verdicts` stays empty here: VerdictOut has no home for a
                # judge's per-criterion breakdown, and the verdict files
                # don't declare the `kind` it requires. The eval data the UI
                # actually renders rides on `judge` below — same shape the
                # legacy opp-detail payload has always carried.
                "verdicts": [],
                "judge": serialize_judge(s.judge),
                "gate": None,
                "preview": None,
            })

    # updated_at: use latest step completed_at or epoch.
    updated_at: _dt.datetime = _EPOCH
    if snap.current_run is not None:
        for s in snap.current_run.steps:
            raw_comp = s.step.completed_at
            if raw_comp:
                try:
                    ts = _dt.datetime.fromisoformat(
                        raw_comp.replace("Z", "+00:00")
                        if isinstance(raw_comp, str) and raw_comp.endswith("Z")
                        else str(raw_comp)
                    )
                    if ts > updated_at:
                        updated_at = ts
                except (ValueError, TypeError):
                    pass

    return {
        "slug": snap.opp.slug,
        "title": snap.opp.display_name,
        "runs": runs,
        "active_run_id": active_run_id,
        "steps": steps,
        "pending_gates": [],
        "scorecard": None,
        "updated_at": updated_at,
    }


# ---------------------------------------------------------------------------
# Task 2.1.3 — GET /w/{workspace_slug}/opps/{slug}
# ---------------------------------------------------------------------------


@router.get(
    "/{slug}",
    summary="Opp Workbench snapshot",
    openapi_extra={"x-mcp-expose": True},
)
def get_opp(
    request: HttpRequest,
    workspace_slug: Annotated[str, Path()],
    slug: Annotated[str, Path()],
    run_id: str | None = None,
    refresh: bool = False,
) -> HttpResponse:
    """Return the full Workbench payload — opp + current_run with steps +
    decisions + phases + pdd_body. Uses the legacy serializer which
    matches the frontend's OppSnapshot shape (the v2 minimal
    OppSnapshotOut schema was a Phase 1 over-simplification).
    ``refresh=true`` rebuilds it from Drive (the Workbench's Refresh)."""
    workspace = resolve_workspace_for_member(request, workspace_slug)
    payload = load_rich_opp_snapshot(workspace, slug, run_id=run_id, refresh=refresh)
    if payload is None:
        raise ProblemError(404, "Opp not found", type_=TYPE_NOT_FOUND)
    etag = compute_etag(payload)
    not_modified = maybe_not_modified(request, etag)
    if not_modified is not None:
        return not_modified
    response = JsonResponse(payload)
    response["ETag"] = etag
    return response


# ---------------------------------------------------------------------------
# Task 2.1.4 helpers — opp create
# ---------------------------------------------------------------------------


def create_opp_and_return_card(workspace, user, body: OppCreateIn) -> dict:
    """Create an opp via the existing creator and return an OppCardOut-compatible dict.

    Delegates to apps.opps.opp_creator.create_opp. The monkeypatch target
    in contract tests is this module-level function. Raises CreateOppError
    on slug collision or invalid input (callers map to 409 / 400).
    """
    from apps.opps import access
    from apps.opps.drive_client import get_drive_client
    from apps.opps.opp_creator import create_opp

    ace_folder_id = access.resolve_ace_root_folder_id(workspace)
    if ace_folder_id is None:
        raise ProblemError(
            404, "ACE root folder not found", type_=TYPE_NOT_FOUND,
            detail="workspace has no drive_root_folder_id configured",
        )

    from apps.service_accounts.exceptions import ServiceAccountNotFound
    try:
        drive = get_drive_client(workspace=workspace)
    except ServiceAccountNotFound as exc:
        raise ProblemError(
            404, "Drive not configured", type_=TYPE_NOT_FOUND, detail=str(exc),
        ) from exc

    result = create_opp(
        drive=drive,
        ace_root_folder_id=ace_folder_id,
        owner=user,
        slug=body.slug,
        display_name=body.title,
        idea=body.idea,
        mode=body.mode,
        pdd=body.pdd,
        workspace=workspace,
    )
    return {
        "slug": result.slug,
        "title": body.title,
        "current_phase": None,
        "current_skill": None,
        "run_count": 1,
        "last_run_id": None,
        # Newly created opp has no run yet — leave None so the UI doesn't
        # render an epoch-zero "last 12/31/1969" timestamp. (#466)
        "updated_at": None,
    }


# ---------------------------------------------------------------------------
# Task 2.1.4 — POST /w/{workspace_slug}/opps
# ---------------------------------------------------------------------------


@router.post("", summary="Create opp")
def create_opp_endpoint(
    request: HttpRequest,
    workspace_slug: Annotated[str, Path()],
    body: OppCreateIn,
) -> HttpResponse:
    from apps.opps.opp_creator import CreateOppError

    workspace = resolve_workspace_for(request, workspace_slug, perms.CONTENT_WRITE)
    try:
        card = create_opp_and_return_card(workspace, request.user, body)
    except CreateOppError as exc:
        if exc.code == "slug-taken":
            raise ProblemError(
                409, "Opp already exists", type_=TYPE_CONFLICT, detail=str(exc),
            ) from exc
        raise ProblemError(400, str(exc), type_=TYPE_VALIDATION, detail=exc.code) from exc
    payload = OppCardOut.model_validate(card).model_dump(mode="json")
    response = JsonResponse(payload, status=201)
    return response


# ---------------------------------------------------------------------------
# Task 2.1.5 helpers — opp patch
# ---------------------------------------------------------------------------


def patch_opp_and_return_card(workspace, slug: str, body: OppPatchIn) -> dict:
    """Apply PATCH body to OppWorkspace DB row and return OppCardOut-compatible dict.

    Currently supports: title (stored as display_name on OppWorkspace).
    Raises CreateOppError("opp-not-found", ...) if the slug doesn't exist on Drive
    (lightweight check via OppWorkspace; missing DB row for a valid Drive opp is
    materialised like the legacy patch_opp does with get_or_create).

    The monkeypatch target in contract tests is this module-level function.
    """
    from apps.opps.models import OppWorkspace
    from apps.opps.opp_creator import CreateOppError

    if body.title is None:
        # No fields to patch; treat as no-op but still verify membership.
        try:
            ow = OppWorkspace.objects.get(workspace=workspace, slug=slug)
        except OppWorkspace.DoesNotExist as exc:
            raise CreateOppError("opp-not-found", f"opp {slug!r} not found") from exc
        return {
            "slug": slug,
            "title": ow.display_name or slug,
            "current_phase": None,
            "current_skill": None,
            "run_count": 0,
            "last_run_id": None,
            # No run completed yet — None instead of epoch-zero. (#466)
            "updated_at": None,
        }

    ow, _ = OppWorkspace.objects.get_or_create(
        workspace=workspace,
        slug=slug,
        defaults={
            "display_name": slug,
            "tenancy": dict(workspace.default_tenancy or {}),
            # created_by is a required FK: without it, naming an opp that
            # has no row yet (one ACE created on Drive only) was a 500.
            "created_by": workspace.created_by,
        },
    )
    ow.display_name = body.title
    ow.save(update_fields=["display_name", "updated_at"])
    return {
        "slug": slug,
        "title": ow.display_name,
        "current_phase": None,
        "current_skill": None,
        "run_count": 0,
        "last_run_id": None,
        # No run completed yet — None instead of epoch-zero. (#466)
        "updated_at": None,
    }


# ---------------------------------------------------------------------------
# Task 2.1.5 — PATCH /w/{workspace_slug}/opps/{slug}
# ---------------------------------------------------------------------------


@router.patch("/{slug}", summary="Update opp")
def update_opp(
    request: HttpRequest,
    workspace_slug: Annotated[str, Path()],
    slug: Annotated[str, Path()],
    body: OppPatchIn,
) -> HttpResponse:
    from apps.opps.opp_creator import CreateOppError

    workspace = resolve_workspace_for(request, workspace_slug, perms.CONTENT_WRITE)
    try:
        card = patch_opp_and_return_card(workspace, slug, body)
    except CreateOppError as exc:
        if exc.code == "opp-not-found":
            raise ProblemError(
                404, "Opp not found", type_=TYPE_NOT_FOUND, detail=str(exc),
            ) from exc
        raise ProblemError(400, str(exc), type_=TYPE_VALIDATION, detail=exc.code) from exc
    payload = OppCardOut.model_validate(card).model_dump(mode="json")
    return JsonResponse(payload, status=200)


# ---------------------------------------------------------------------------
# Task 2.1.6 helpers — opp delete
# ---------------------------------------------------------------------------


def delete_opp_by_slug(workspace, slug: str) -> None:
    """Delete an opp from Drive + cascade-delete linked sessions.

    Delegates to apps.opps.sync.delete_opp_folder and replicates the
    OppWorkspace + Session cleanup from the legacy delete_opp view.
    Raises FileNotFoundError when the opp doesn't exist in Drive.

    The monkeypatch target in contract tests is this module-level function.
    """
    from django.db import transaction

    from apps.opps import access
    from apps.opps.drive_client import get_drive_client
    from apps.opps.models import OppWorkspace
    from apps.opps.sync import delete_opp_folder
    from apps.service_accounts.exceptions import ServiceAccountNotFound
    from apps.sessions.models import Session

    ace_folder_id = access.resolve_ace_root_folder_id(workspace)
    if ace_folder_id is None:
        raise FileNotFoundError(f"no opp named {slug!r} — ACE root folder not configured")

    try:
        drive = get_drive_client(workspace=workspace)
    except ServiceAccountNotFound as exc:
        raise FileNotFoundError(f"Drive not configured: {exc}") from exc

    delete_opp_folder(drive, ace_folder_id=ace_folder_id, slug=slug)

    with transaction.atomic():
        # This workspace's sessions only. A session with no workspace is its
        # owner's alone (ingest without a workspace) and may share the slug
        # with an opp in any tenant: it is not this opp's to delete.
        Session.objects.filter(opp_slug=slug, workspace=workspace).delete()
        OppWorkspace.objects.filter(workspace=workspace, slug=slug).delete()


# ---------------------------------------------------------------------------
# Task 2.1.6 — DELETE /w/{workspace_slug}/opps/{slug}
# ---------------------------------------------------------------------------


@router.delete("/{slug}", summary="Delete opp")
def delete_opp(
    request: HttpRequest,
    workspace_slug: Annotated[str, Path()],
    slug: Annotated[str, Path()],
) -> HttpResponse:
    workspace = resolve_workspace_for(request, workspace_slug, perms.CONTENT_WRITE)
    try:
        delete_opp_by_slug(workspace, slug)
    except FileNotFoundError as exc:
        raise ProblemError(
            404, "Opp not found", type_=TYPE_NOT_FOUND, detail=str(exc),
        ) from exc
    return HttpResponse(status=204)


# ---------------------------------------------------------------------------
# Task 2.1.7 helpers — list runs
# ---------------------------------------------------------------------------


def _phase_display_index() -> dict[str, tuple[str, int]]:
    """Return {phase_name: (phase_display, phase_ordinal)} from the ACE plugin.

    Used to enrich RunSummary dicts on the way out so the frontend's
    OppCardRunsStrip can render "P{ordinal}" chips and human-readable
    phase labels in tooltips. Empty dict if the plugin can't be read —
    callers degrade to the bare phase slug.
    """
    from django.conf import settings  # noqa: PLC0415

    from apps.system.reader import load_system_overview  # noqa: PLC0415

    plugin_path = getattr(settings, "ACE_PLUGIN_PATH", "") or ""
    if not plugin_path:
        return {}
    overview = load_system_overview(plugin_path)
    return {
        p["name"]: (p.get("display_name") or p["name"], int(p.get("ordinal") or 0))
        for p in overview.get("phases", [])
    }


def _skill_display_index() -> dict[str, str]:
    """Return {skill_name: skill_display} from the ACE plugin's skill registry."""
    from apps.system.reader import get_skill_phase_index  # noqa: PLC0415

    return {
        name: entry.get("skill_display") or name
        for name, entry in get_skill_phase_index().items()
    }


def _serialize_card_runs_summary(
    runs: list,
    *,
    phase_meta: dict[str, tuple[str, int]],
    skill_phase_index: dict[str, str],
) -> list[dict]:
    """Serialize an OppCard.runs_summary list to the dict shape the Opps-list
    frontend expects on each card.

    Mirrors the enrichment ``list_opp_runs_for_workspace`` applies to its
    own RunSummary dicts (current_phase_display / current_phase_ordinal /
    latest_phase_done_display / latest_phase_done_ordinal /
    current_step_display) so the OppCardRunsStrip can render colored
    "P{ordinal}" chips without firing a per-card /opps/<slug>/runs call.
    See #512.

    Drops the internal ``folder_id`` field — the frontend doesn't need
    it and the legacy RunSummary type doesn't declare it.

    Also drops ``phase_states``. This payload is rendered for EVERY opp on
    the list page (#512 exists to keep it a single call), and the card only
    draws a "P{ordinal}" chip per run — it never draws per-phase segments.
    Carrying ~10 objects per run per opp here would be a few hundred KB of
    payload nothing renders. The workbench runs endpoint keeps the field.
    """
    from dataclasses import fields as dataclass_fields  # noqa: PLC0415

    out: list[dict] = []
    for r in runs:
        # NOT asdict(): this list is served from a Redis snapshot cache, so a
        # RunSummary unpickled from an entry written before a field existed
        # has no such attribute and asdict() raises AttributeError — which is
        # exactly how adding `phase_states` took /opps to a hard 500 for every
        # workspace with a warm cache. The cache version guards correctness;
        # this guards AVAILABILITY, so a future missed bump degrades one card
        # instead of the whole page.
        rich = {
            f.name: getattr(r, f.name, None)
            for f in dataclass_fields(r)
        }
        rich.pop("folder_id", None)
        rich.pop("phase_states", None)
        cur_display, cur_ord = phase_meta.get(r.current_phase or "", (None, None))
        rich["current_phase_display"] = cur_display
        rich["current_phase_ordinal"] = cur_ord
        done_display, done_ord = phase_meta.get(r.latest_phase_done or "", (None, None))
        rich["latest_phase_done_display"] = done_display
        rich["latest_phase_done_ordinal"] = done_ord
        rich["current_step_display"] = skill_phase_index.get(r.current_step or "")
        # Normalise last_actor_at to ISO string (yaml may parse it as
        # datetime). Matches serialize_opp_snapshot's handling.
        raw_ts = rich.get("last_actor_at")
        if isinstance(raw_ts, dt.datetime):
            rich["last_actor_at"] = raw_ts.isoformat().replace("+00:00", "Z")
        out.append(rich)
    return out


def _run_execution_for(workspace, slug: str, run_id: str) -> dict | None:
    """The canopy execution state for one run, or None if it never went to canopy.

    Never raises: the runs list is the opp workbench's primary read and must not
    fail because canopy is having a bad minute.
    """
    from apps.sessions.models import Session

    session = (
        Session.objects.filter(workspace=workspace, opp_slug=slug, opp_run_id=run_id)
        .exclude(canopy_session_id="")
        .order_by("-created_at")
        .first()
    )
    if session is None:
        return None
    try:
        from apps.canopy.run_state import execution_state

        return execution_state(session)
    except Exception:  # noqa: BLE001
        return None


def list_opp_runs_for_workspace(workspace, slug: str) -> list[dict]:
    """Return a list of run dicts shaped for OppRunOut.

    Wraps list_opp_runs from apps/opps/sync.py. Returns [] when the
    opp has no runs/ subfolder (legacy flat layout). Raises
    ``DriveUnreadable`` when the listing failed; a run whose own state could
    not be read is still listed, with ``unreadable: true``.

    The monkeypatch target in contract tests is this module-level function.
    """
    from apps.opps import access, drive_health
    from apps.opps.sync import list_opp_runs

    ace_folder_id = access.resolve_ace_root_folder_id(workspace)
    if ace_folder_id is None:
        return []

    drive = drive_health.reading_client(workspace, bypass=True)
    runs = list_opp_runs(drive, ace_root_folder_id=ace_folder_id, opp_slug=slug)
    drive_health.note_partial(f"runs of {slug}", drive)
    out: list[dict] = []
    from dataclasses import fields as dataclass_fields
    phase_meta = _phase_display_index()
    skill_phase_index = _skill_display_index()
    for r in runs:
        # Dump the FULL RunSummary dataclass so the frontend gets
        # current_phase / phases_done / phases_total / last_actor_at /
        # lifecycle_status / latest_phase_done etc. Read defensively rather
        # than via asdict() — same reason as the card serializer above.
        rich = {f.name: getattr(r, f.name, None) for f in dataclass_fields(r)}
        # KEEP folder_id: the cross-run strip deep-links each row straight to
        # its Drive run folder, which needs exactly this id. It was dropped
        # when nothing rendered it; the TS RunSummary now declares it.
        # Enrich phase / step references with the plugin's display name +
        # ordinal so the OppCardRunsStrip chip can render "P3" instead of
        # "—" and tooltips can show capitalized phase labels.
        cur_display, cur_ord = phase_meta.get(r.current_phase or "", (None, None))
        rich["current_phase_display"] = cur_display
        rich["current_phase_ordinal"] = cur_ord
        done_display, done_ord = phase_meta.get(r.latest_phase_done or "", (None, None))
        rich["latest_phase_done_display"] = done_display
        rich["latest_phase_done_ordinal"] = done_ord
        rich["current_step_display"] = skill_phase_index.get(r.current_step or "")
        # Add the lighter v2-style fields too (some consumers still use them).
        raw = r.last_actor_at
        started_at: dt.datetime
        if raw and isinstance(raw, str):
            try:
                started_at = dt.datetime.fromisoformat(raw.replace("Z", "+00:00"))
            except ValueError:
                started_at = _EPOCH
        elif isinstance(raw, dt.datetime):
            started_at = raw
        else:
            started_at = _EPOCH
        rich["label"] = r.run_id
        rich["started_at"] = started_at
        rich["finished_at"] = None
        rich["is_active"] = (r.lifecycle_status != "complete")
        rich["scorecard"] = None
        # Execution state (spec 2026-07-26, item 6). A run whose canopy turn no
        # runner can claim must not render as "queued" — that is exactly the
        # "looks like it is working" failure this exists to remove. None when the
        # run was never dispatched to canopy (legacy/local execution).
        # Read-only (`execution_state`, not `reconcile_session`): a list read
        # must not write.
        rich["execution"] = _run_execution_for(workspace, slug, r.run_id)
        out.append(rich)
    return out


# ---------------------------------------------------------------------------
# Task 2.1.7 — GET /w/{workspace_slug}/opps/{slug}/runs
# ---------------------------------------------------------------------------


@router.get(
    "/{slug}/runs",
    response={200: dict},
    summary="List runs for opp",
    openapi_extra={"x-mcp-expose": True},
)
def list_runs(
    request: HttpRequest,
    workspace_slug: Annotated[str, Path()],
    slug: Annotated[str, Path()],
    offset: int = 0,
    limit: int = 50,
    archived: str = "exclude",
) -> HttpResponse:
    """Return the full RunSummary shape (current_phase + phases_done +
    last_actor_at + lifecycle_status + ...) the frontend renders for
    each row in the opp card's expanded RUNS panel. Bypasses OppRunOut's
    thin schema — the Phase 1 v2 shape was over-simplified."""
    workspace = resolve_workspace_for_member(request, workspace_slug)
    runs = list_opp_runs_for_workspace(workspace, slug)
    # ``archived``: exclude (default) hides archived runs, only lists just
    # them, include returns both. get_run below is unfiltered on purpose, so
    # a link to an archived run keeps working.
    if archived not in ("exclude", "only", "include"):
        raise ProblemError(
            400, "Invalid archived filter", type_=TYPE_VALIDATION,
            detail="archived must be exclude, only or include",
        )
    if archived != "include":
        hidden = archive.archived_ids(workspace, slug)
        runs = [r for r in runs if (r["run_id"] in hidden) == (archived == "only")]
    items = list(runs[offset:offset + limit])
    return JsonResponse({
        "items": items,
        "total": len(runs),
        "offset": offset,
        "limit": limit,
    })


# ---------------------------------------------------------------------------
# Task 2.1.8 — GET /w/{workspace_slug}/opps/{slug}/runs/{run_id}
# ---------------------------------------------------------------------------


@router.get(
    "/{slug}/runs/{run_id}",
    response={200: dict},
    summary="Run detail",
    openapi_extra={"x-mcp-expose": True},
)
def get_run(
    request: HttpRequest,
    workspace_slug: Annotated[str, Path()],
    slug: Annotated[str, Path()],
    run_id: Annotated[str, Path()],
) -> HttpResponse:
    # Return the full enriched RunSummary dict, mirroring `list_runs`.
    # `OppRunOut` is a StrictModel (extra="forbid"); the enriched dict
    # carries ~12 fields it doesn't declare (current_phase, phases_done,
    # lifecycle_status, *_display, started_at, …), so routing it through
    # `OppRunOut.model_validate` raised a ValidationError → HTTP 500 on
    # every run-detail fetch. JsonResponse uses DjangoJSONEncoder, which
    # serializes the `started_at` datetime — same path `list_runs` uses.
    workspace = resolve_workspace_for_member(request, workspace_slug)
    runs = list_opp_runs_for_workspace(workspace, slug)
    match = next((r for r in runs if r["run_id"] == run_id), None)
    if match is None:
        raise ProblemError(404, "Run not found", type_=TYPE_NOT_FOUND)
    return JsonResponse(match)


# ---------------------------------------------------------------------------
# Run replay — GET /w/{workspace_slug}/opps/{slug}/runs/{run_id}/replay
# docs/architecture/opp-runs-replay.md § Run replay
# ---------------------------------------------------------------------------


def load_replay_payload(workspace, slug: str, run_id: str) -> dict | None:
    """Build the replay payload for one run, or None when it doesn't exist.

    Derived entirely from the rich Workbench snapshot, so it rides the same
    snapshot cache and freshness overlays. The monkeypatch target in contract
    tests is this module-level function.
    """
    from apps.opps.replay import build_replay_payload

    snapshot = load_rich_opp_snapshot(workspace, slug, run_id=run_id)
    if snapshot is None:
        return None
    return build_replay_payload(snapshot, run_id=run_id)


@router.get(
    "/{slug}/runs/{run_id}/replay",
    response={200: dict},
    summary="Run replay payload",
)
def get_run_replay(
    request: HttpRequest,
    workspace_slug: Annotated[str, Path()],
    slug: Annotated[str, Path()],
    run_id: Annotated[str, Path()],
) -> HttpResponse:
    """One saved run, as the beat stream the Phases screen replays.

    Returns ``response={200: dict}`` deliberately — the payload nests the
    legacy ``serialize_opp_*`` step/judge/decision shapes, which a thin
    Pydantic schema would silently drop fields from (see
    docs/architecture/opp-workbench.md, "Rich response shapes over strict
    Pydantic outputs").
    """
    workspace = resolve_workspace_for_member(request, workspace_slug)
    payload = load_replay_payload(workspace, slug, run_id)
    if payload is None:
        raise ProblemError(404, "Run not found", type_=TYPE_NOT_FOUND)
    etag = compute_etag(payload)
    not_modified = maybe_not_modified(request, etag)
    if not_modified is not None:
        return not_modified
    response = JsonResponse(payload)
    response["ETag"] = etag
    return response


# ---------------------------------------------------------------------------
# Run flow — GET /w/{workspace_slug}/opps/{slug}/runs/{run_id}/flow
# docs/architecture/opp-runs-replay.md § What the run built
# ---------------------------------------------------------------------------


def load_flow_payload(workspace, slug: str, run_id: str) -> dict | None:
    """What each step of one run takes in and hands on, or None when the run
    doesn't exist. The replay's ``flow`` without the replay: the Phases
    screen's rail shows it on every visit, and building the whole beat stream
    for that would be wasted work."""
    from apps.opps.replay import build_flow, build_ladder

    snapshot = load_rich_opp_snapshot(workspace, slug, run_id=run_id)
    if snapshot is None:
        return None
    return {"flow": build_flow(build_ladder(snapshot))}


@router.get(
    "/{slug}/runs/{run_id}/flow",
    response={200: dict},
    summary="What each step of a run takes in and hands on",
)
def get_run_flow(
    request: HttpRequest,
    workspace_slug: Annotated[str, Path()],
    slug: Annotated[str, Path()],
    run_id: Annotated[str, Path()],
) -> HttpResponse:
    """``{flow: {skill: {inputs, outputs}}}`` — the flow the plugin's artifact
    manifest DECLARES (``producedBy`` / ``consumedBy``), not a trace of this
    run's reads. Same shape as the replay payload's ``flow``."""
    workspace = resolve_workspace_for_member(request, workspace_slug)
    payload = load_flow_payload(workspace, slug, run_id)
    if payload is None:
        raise ProblemError(404, "Run not found", type_=TYPE_NOT_FOUND)
    etag = compute_etag(payload)
    not_modified = maybe_not_modified(request, etag)
    if not_modified is not None:
        return not_modified
    response = JsonResponse(payload)
    response["ETag"] = etag
    return response


# ---------------------------------------------------------------------------
# Preview gaps — GET /w/{workspace_slug}/opps/{slug}/runs/{run_id}/preview-gaps
# docs/architecture/opp-runs-replay.md § Output previews
# ---------------------------------------------------------------------------


def load_preview_gaps(
    workspace, slug: str, run_id: str, *, refresh: bool = False,
) -> dict | None:
    """The run's outputs the page can neither show as a file nor picture, or
    None when the run doesn't exist. The monkeypatch target for tests."""
    from apps.opps.drive_client import get_drive_client
    from apps.opps.preview_gaps import build_preview_gaps

    snapshot = load_rich_opp_snapshot(workspace, slug, run_id=run_id, refresh=refresh)
    if snapshot is None or (snapshot.get("current_run") or {}).get("run_id") != run_id:
        # The loader falls back to the latest run for an unknown id; a work
        # list for the wrong run would send the capturer to photograph it.
        return None
    return build_preview_gaps(snapshot, get_drive_client(workspace=workspace))


@router.get(
    "/{slug}/runs/{run_id}/preview-gaps",
    response={200: dict},
    summary="Outputs of a run with neither an in-page view nor a screenshot",
)
def get_run_preview_gaps(
    request: HttpRequest,
    workspace_slug: Annotated[str, Path()],
    slug: Annotated[str, Path()],
    run_id: Annotated[str, Path()],
    refresh: bool = False,
) -> HttpResponse:
    """``{run_id, outputs: [{id, phase, output_key, kind, title, url, file_id,
    reason, auth}], covered}``. ``refresh=true`` rebuilds the run from Drive
    first — what the capture skill asks after writing, so its report sees its
    own screenshots. Every output ace-web lists should be a file the
    page draws or have a screenshot; ``outputs`` is what isn't yet, and it is
    the ACE plugin's ``output-preview-capture`` work list. ``output_key`` is the
    key a ``_previews.yaml`` must name; ``auth`` which signed-in session opens
    ``url``."""
    from apps.service_accounts.exceptions import ServiceAccountNotFound

    workspace = resolve_workspace_for_member(request, workspace_slug)
    try:
        payload = load_preview_gaps(workspace, slug, run_id, refresh=refresh)
    except ServiceAccountNotFound as exc:
        raise ProblemError(
            503, "This workspace has no Drive access", type_=TYPE_VALIDATION, detail=str(exc),
        ) from exc
    if payload is None:
        raise ProblemError(404, "Run not found", type_=TYPE_NOT_FOUND)
    return JsonResponse(payload)


# ---------------------------------------------------------------------------
# Task 2.1.9 helpers — delete run
# ---------------------------------------------------------------------------


def delete_run_by_id(workspace, slug: str, run_id: str) -> None:
    """Trash a single run folder via drive.

    Delegates to apps/opps/sync.delete_run_folder and clears workspace cache.
    Raises FileNotFoundError when the run doesn't exist.

    The monkeypatch target in contract tests is this module-level function.
    """
    from apps.opps import access, snapshot_cache
    from apps.opps.drive_client import get_drive_client
    from apps.opps.sync import delete_run_folder
    from apps.service_accounts.exceptions import ServiceAccountNotFound

    ace_folder_id = access.resolve_ace_root_folder_id(workspace)
    if ace_folder_id is None:
        raise FileNotFoundError(f"no opp named {slug!r} — ACE root folder not configured")

    try:
        drive = get_drive_client(workspace=workspace)
    except ServiceAccountNotFound as exc:
        raise FileNotFoundError(f"Drive not configured: {exc}") from exc

    delete_run_folder(drive, ace_folder_id=ace_folder_id, opp_slug=slug, run_id=run_id)
    snapshot_cache.clear_workspace(workspace.pk)


# ---------------------------------------------------------------------------
# Task 2.1.9 — DELETE /w/{workspace_slug}/opps/{slug}/runs/{run_id}
# ---------------------------------------------------------------------------


@router.delete("/{slug}/runs/{run_id}", summary="Delete run")
def delete_run(
    request: HttpRequest,
    workspace_slug: Annotated[str, Path()],
    slug: Annotated[str, Path()],
    run_id: Annotated[str, Path()],
) -> HttpResponse:
    workspace = resolve_workspace_for(request, workspace_slug, perms.CONTENT_WRITE)
    try:
        delete_run_by_id(workspace, slug, run_id)
    except FileNotFoundError as exc:
        raise ProblemError(
            404, "Run not found", type_=TYPE_NOT_FOUND, detail=str(exc),
        ) from exc
    return HttpResponse(status=204)


# ---------------------------------------------------------------------------
# Archive — hide a run from the default views without touching Drive
# ---------------------------------------------------------------------------


@router.post("/{slug}/runs/{run_id}/archive", summary="Archive run")
def archive_run(
    request: HttpRequest,
    workspace_slug: Annotated[str, Path()],
    slug: Annotated[str, Path()],
    run_id: Annotated[str, Path()],
) -> HttpResponse:
    workspace = resolve_workspace_for(request, workspace_slug, perms.CONTENT_WRITE)
    archive.archive_run(workspace, slug, run_id, request.user)
    return HttpResponse(status=204)


@router.delete("/{slug}/runs/{run_id}/archive", summary="Unarchive run")
def unarchive_run(
    request: HttpRequest,
    workspace_slug: Annotated[str, Path()],
    slug: Annotated[str, Path()],
    run_id: Annotated[str, Path()],
) -> HttpResponse:
    workspace = resolve_workspace_for(request, workspace_slug, perms.CONTENT_WRITE)
    if not archive.unarchive_run(workspace, slug, run_id):
        raise ProblemError(
            404, "Run is not archived", type_=TYPE_NOT_FOUND,
            detail=f"{slug}/{run_id} is not in the archive",
        )
    return HttpResponse(status=204)


# ---------------------------------------------------------------------------
# Task 2.1.10 helpers — step detail
# ---------------------------------------------------------------------------


def load_step_snapshot(
    workspace, slug: str, skill: str, *, run_id: str | None = None
) -> dict | None:
    """Load a single step from an OppSnapshot and return a StepSnapshotOut-compatible dict.

    Returns None when the opp doesn't exist, or a dict with 'not_found'
    key set to 'opp' or 'skill' for downstream disambiguation.

    The monkeypatch target in contract tests is this module-level function.
    """
    snap = load_opp_snapshot(workspace, slug, run_id=run_id)
    if snap is None:
        return None
    for step in snap.get("steps", []):
        if step["skill"] == skill:
            return step
    return {"_not_found": "skill"}


# ---------------------------------------------------------------------------
# Task 2.1.10 — GET /w/{workspace_slug}/opps/{slug}/steps/{skill}
# ---------------------------------------------------------------------------


@router.get(
    "/{slug}/steps/{skill}",
    response=StepSnapshotOut,
    summary="Step detail",
    openapi_extra={"x-mcp-expose": True},
)
def get_step(
    request: HttpRequest,
    workspace_slug: Annotated[str, Path()],
    slug: Annotated[str, Path()],
    skill: Annotated[str, Path()],
    run_id: str | None = None,
) -> StepSnapshotOut:
    workspace = resolve_workspace_for_member(request, workspace_slug)
    step = load_step_snapshot(workspace, slug, skill, run_id=run_id)
    if step is None:
        raise ProblemError(404, "Opp not found", type_=TYPE_NOT_FOUND)
    if step.get("_not_found") == "skill":
        raise ProblemError(
            404, f"Step {skill!r} not found", type_=TYPE_NOT_FOUND,
        )
    return StepSnapshotOut.model_validate(step)


# ---------------------------------------------------------------------------
# Task 2.1.11 helpers — artifact read (metadata)
# ---------------------------------------------------------------------------


def load_artifact_meta(
    workspace, slug: str, artifact_id: str, *, run_id: str | None = None
) -> dict | None:
    """Find an artifact by Drive file_id across all steps of an OppSnapshot.

    Returns a StepArtifactOut-compatible dict, or None if not found.
    The monkeypatch target in contract tests is this module-level function.
    """
    snap = load_opp_snapshot(workspace, slug, run_id=run_id)
    if snap is None:
        return None
    for step in snap.get("steps", []):
        for artifact in step.get("artifacts", []):
            if artifact["id"] == artifact_id:
                return artifact
    return {"_not_found": True}


# ---------------------------------------------------------------------------
# Task 2.1.11 — GET /w/{workspace_slug}/opps/{slug}/artifacts/{artifact_id}
# ---------------------------------------------------------------------------


@router.get(
    "/{slug}/artifacts/{artifact_id}",
    response=StepArtifactOut,
    summary="Artifact metadata",
    openapi_extra={"x-mcp-expose": True},
)
def get_artifact(
    request: HttpRequest,
    workspace_slug: Annotated[str, Path()],
    slug: Annotated[str, Path()],
    artifact_id: Annotated[str, Path()],
    run_id: str | None = None,
) -> StepArtifactOut:
    workspace = resolve_workspace_for_member(request, workspace_slug)
    artifact = load_artifact_meta(workspace, slug, artifact_id, run_id=run_id)
    if artifact is None:
        raise ProblemError(404, "Opp not found", type_=TYPE_NOT_FOUND)
    if artifact.get("_not_found"):
        raise ProblemError(
            404, f"Artifact {artifact_id!r} not found", type_=TYPE_NOT_FOUND,
        )
    return StepArtifactOut.model_validate(artifact)


# ---------------------------------------------------------------------------
# Task 2.1.12 helpers — artifact binary download
# ---------------------------------------------------------------------------


def download_artifact_bytes(
    workspace, slug: str, artifact_id: str, *, run_id: str | None = None
) -> tuple[bytes, str]:
    """Download Drive binary for a given artifact_id.

    ``run_id`` selects which run to search; omitting it keeps the previous
    behaviour of using the opp's current run. The frontend has always sent
    it, so without this an artifact on any non-current run 404'd even
    though the step listing beside it resolved fine.

    Returns (content_bytes, mime_type). Raises FileNotFoundError when the
    opp or artifact doesn't exist. The monkeypatch target for contract tests.
    """
    from apps.opps import access
    from apps.opps.drive_client import get_drive_client
    from apps.opps.sync import load_opp
    from apps.service_accounts.exceptions import ServiceAccountNotFound

    ace_folder_id = access.resolve_ace_root_folder_id(workspace)
    if ace_folder_id is None:
        raise FileNotFoundError("ACE root folder not configured")

    try:
        drive = get_drive_client(workspace=workspace)
    except ServiceAccountNotFound as exc:
        raise FileNotFoundError(f"Drive not configured: {exc}") from exc

    try:
        snap = load_opp(drive, ace_folder_id=ace_folder_id, slug=slug, run_id=run_id)
    except FileNotFoundError:
        raise

    def _fetch(file_id: str, mime_type: str | None) -> tuple[bytes, str]:
        content = drive.get_content(file_id, mime_type)
        body = content.content
        return (
            body.encode() if isinstance(body, str) else body,
            mime_type or "application/octet-stream",
        )

    # Search all steps for the artifact by id.
    for step_snap in snap.current_run.steps:
        for artifact in step_snap.artifacts:
            if artifact.drive_file_id == artifact_id:
                return _fetch(artifact.drive_file_id, artifact.mime_type)

    # Not every artifact belongs to a STEP. `decisions.yaml` lives at the
    # run root, and a cold load_opp attributes it to no step — so a
    # step-only scan 404s it while the step listing beside it lists it
    # happily (that listing is served from a cached snapshot which still
    # attributes it). Fall back to the run folder itself.
    #
    # Scoped deliberately: we resolve the id WITHIN this run's folder rather
    # than fetching whatever id we were handed. The scan is the
    # authorization boundary — without it any workspace member could read
    # any Drive file the service account can see.
    run_folder_id = getattr(snap.current_run, "folder_id", "") or ""
    if run_folder_id:
        lister = getattr(drive, "list_folder", None) or getattr(drive, "list_files", None)
        for f in (lister(run_folder_id) if lister else []):
            if getattr(f, "id", None) == artifact_id:
                return _fetch(f.id, getattr(f, "mime_type", None))

    raise FileNotFoundError(f"artifact {artifact_id!r} not found")


# ---------------------------------------------------------------------------
# Task 2.1.12 — GET /w/{workspace_slug}/opps/{slug}/artifacts/{artifact_id}/download
# ---------------------------------------------------------------------------


@router.get(
    "/{slug}/artifacts/{artifact_id}/download",
    summary="Download artifact binary",
)
def download_artifact(
    request: HttpRequest,
    workspace_slug: Annotated[str, Path()],
    slug: Annotated[str, Path()],
    artifact_id: Annotated[str, Path()],
    run_id: str | None = None,
) -> HttpResponse:
    workspace = resolve_workspace_for_member(request, workspace_slug)
    try:
        data, mime_type = download_artifact_bytes(
            workspace, slug, artifact_id, run_id=run_id
        )
    except FileNotFoundError as exc:
        raise ProblemError(
            404, "Artifact not found", type_=TYPE_NOT_FOUND, detail=str(exc),
        ) from exc
    from apps.common.served_files import harden

    return harden(HttpResponse(data, content_type=mime_type))


# ---------------------------------------------------------------------------
# GET /w/{workspace_slug}/opps/{slug}/artifacts/{artifact_id}/view
# docs/architecture/opp-runs-replay.md § Viewers
# ---------------------------------------------------------------------------


def load_artifact_view(workspace, slug: str, artifact_id: str, *, run_id: str | None = None):
    """A run file in the shape the in-page viewer renders.

    Returns an ``artifact_view.ArtifactView``; raises the module's
    ``ArtifactNotFound`` / ``ArtifactTooLarge`` / ``ArtifactNotViewable``.
    Resolution runs against the CACHED rich snapshot (step artifacts +
    product file ids), so opening a file costs its own Drive read, not a
    cold opp load. The monkeypatch target for tests.
    """
    from django.db import connection

    from apps.opps import artifact_view
    from apps.opps.drive_client import get_drive_client
    from apps.service_accounts.exceptions import ServiceAccountNotFound

    snapshot = load_rich_opp_snapshot(workspace, slug, run_id=run_id)
    if snapshot is None:
        raise artifact_view.ArtifactNotFound(slug)
    if run_id and (snapshot.get("current_run") or {}).get("run_id") != run_id:
        # The snapshot loader falls back to the latest run for an unknown id;
        # a file must never resolve against a run other than the one named.
        raise artifact_view.ArtifactNotFound(run_id)
    try:
        drive = get_drive_client(workspace=workspace)
    except ServiceAccountNotFound as exc:
        raise artifact_view.ArtifactNotFound(str(exc)) from exc
    # Everything below is Drive I/O (~1s a file). Hand the pooled DB
    # connection back first: a page of screenshots fires dozens of these at
    # once, and holding a connection through each download exhausted the
    # 8-slot pool — the rest waited out the pool timeout and 503'd, leaving
    # blank tiles. A later DB touch in the request just checks one out again.
    connection.close()
    meta = artifact_view.resolve(drive, snapshot, artifact_id)
    return artifact_view.render(drive, meta)


@router.get(
    "/{slug}/artifacts/{artifact_id}/view",
    summary="View a run file in-page",
)
def view_artifact(
    request: HttpRequest,
    workspace_slug: Annotated[str, Path()],
    slug: Annotated[str, Path()],
    artifact_id: Annotated[str, Path()],
    run_id: str | None = None,
) -> HttpResponse:
    """A run file (step artifact or product) rendered for the in-page viewer:
    markdown for prose Docs, PDF for decks, CSV for sheets, bytes for media.
    The response's Content-Type is what the viewer dispatches on."""
    from urllib.parse import quote

    from apps.opps import artifact_view

    workspace = resolve_workspace_for_member(request, workspace_slug)
    try:
        view = load_artifact_view(workspace, slug, artifact_id, run_id=run_id)
    except artifact_view.ArtifactNotFound as exc:
        raise ProblemError(
            404, "File not found in this run", type_=TYPE_NOT_FOUND, detail=str(exc),
        ) from exc
    except artifact_view.ArtifactTooLarge as exc:
        raise ProblemError(
            413, "Too large to show in the page", type_=TYPE_VALIDATION, detail=str(exc),
        ) from exc
    except artifact_view.ArtifactNotViewable as exc:
        raise ProblemError(
            415, "No in-page viewer for this file type", type_=TYPE_VALIDATION, detail=str(exc),
        ) from exc
    response = HttpResponse(view.body, content_type=view.content_type)
    # Header values must be latin-1; names can carry anything.
    response["X-Artifact-Name"] = quote(view.name)
    if view.web_link:
        response["X-Drive-Link"] = view.web_link
    response["Cache-Control"] = "private, max-age=300"
    from apps.common.served_files import harden

    return harden(response, filename=view.name)


# ---------------------------------------------------------------------------
# Task 2.1.13 helpers — fork opp
# ---------------------------------------------------------------------------


def _write_fork_progress(workspace, slug: str, source_run_id: str):
    """Build the ``progress_cb`` the forker reports through.

    Writes each payload under TWO keys: the fork's own
    ``(slug, source_run_id)`` key and the per-opp ``_latest`` alias.
    A poll that omits ``?source_run_id=`` reads the alias, and before
    ace-web#734 that meant a fork started WITH a source run-id was
    invisible to it — seven consecutive polls returned ``status:
    unknown`` while folders were visibly landing in Drive, which is
    exactly the signal that invites a retry and a second partial fork.

    The alias is per-opp, so a second fork of the same opp overwrites
    it. That's the intended reading of "latest": one fork per opp is
    in flight at a time, and the alias answers "what is happening to
    this opp right now?".
    """
    from django.core.cache import cache

    from apps.opps.views_write import _FORK_PROGRESS_TTL, _fork_progress_key

    keys = {
        _fork_progress_key(workspace, slug, source_run_id),
        _fork_progress_key(workspace, slug, ""),
    }

    def _write(payload: dict) -> None:
        for key in keys:
            cache.set(key, payload, timeout=_FORK_PROGRESS_TTL)

    return _write


def fork_opp_and_return(workspace, user, slug: str, body: OppForkIn) -> dict:
    """Fork a run in this opp. Returns OppForkOut-compatible dict.

    Delegates to apps.opps.opp_forker.fork_opp. Raises ForkOppError on
    expected error cases (callers map to 400/404/409).
    The monkeypatch target in contract tests is this module-level function.
    """
    from apps.opps import access
    from apps.opps.drive_client import get_drive_client
    from apps.opps.opp_forker import fork_opp
    from apps.service_accounts.exceptions import ServiceAccountNotFound

    ace_folder_id = access.resolve_ace_root_folder_id(workspace)
    if ace_folder_id is None:
        raise ProblemError(404, "ACE root folder not found", type_=TYPE_NOT_FOUND)

    try:
        drive = get_drive_client(workspace=workspace)
    except ServiceAccountNotFound as exc:
        raise ProblemError(
            404, "Drive not configured", type_=TYPE_NOT_FOUND, detail=str(exc),
        ) from exc

    from apps.opps.attribution import resolve_requested_by

    requested_by = resolve_requested_by(user, body.requested_by)
    source_run_id = body.source_run_id or None
    write_progress = _write_fork_progress(workspace, slug, source_run_id or "")

    result = fork_opp(
        drive=drive,
        ace_root_folder_id=ace_folder_id,
        owner=user,
        source_slug=slug,
        fork_at_phase=body.fork_at_phase,
        fork_at_skill=body.fork_at_skill,
        source_run_id=source_run_id,
        workspace=workspace,
        progress_cb=write_progress,
        edits=[e.model_dump() for e in body.edits] if body.edits else None,
        mode=body.mode,
        feedback=body.feedback,
        requested_by=requested_by,
    )
    from apps.opps.decisions_buffer import clear_edits
    clear_edits(workspace.pk, slug, source_run_id or "")
    return {
        "slug": result.opp_slug,
        "run_id": result.new_run_id,
        "working_session_slug": result.working_session.slug,
        "carried": carried.as_dict() if (carried := getattr(result, "carried", None)) else None,
        "initiated_by": getattr(user, "email", None),
        "requested_by": requested_by,
    }


# ---------------------------------------------------------------------------
# Task 2.1.13 — POST /w/{workspace_slug}/opps/{slug}/fork
# ---------------------------------------------------------------------------


@router.post("/{slug}/fork", summary="Fork opp run (blocking)")
def fork_opp_endpoint(
    request: HttpRequest,
    workspace_slug: Annotated[str, Path()],
    slug: Annotated[str, Path()],
    body: OppForkIn,
) -> HttpResponse:
    """Mint a new run seeded from a prior run's upstream artifacts.

    **This endpoint BLOCKS for the whole Drive copy** — one
    ``copy_file`` per artifact at ~150 ms each, so a large run takes
    minutes and can exceed a client or proxy read timeout. It is not
    fire-and-forget, and the 201 is the only place the new run-id
    appears in the response.

    A caller that can't hold the connection (or whose POST times out)
    must NOT retry — a retry mints a *second* run and copies everything
    again. Poll ``GET .../fork/status`` instead: it reports
    ``new_run_id`` from the moment the run folder is created, then
    ``done`` or ``error`` when the fork settles. The run folder carries
    a valid ``run_state.yaml`` before the first artifact is copied, so
    even an interrupted fork yields a run that ``/ace:run
    <opp>/<run-id>`` can resume (ace-web#734).
    """
    from apps.opps.attribution import RequestedByForbidden
    from apps.opps.opp_forker import ForkOppError

    workspace = resolve_workspace_for(request, workspace_slug, perms.CONTENT_WRITE)
    try:
        result = fork_opp_and_return(workspace, request.user, slug, body)
    except RequestedByForbidden as exc:
        raise ProblemError(
            400, "requested_by must be you", type_=TYPE_VALIDATION, detail=str(exc),
            extras={"code": "requested_by_forbidden"},
        ) from exc
    except ForkOppError as exc:
        if exc.code in ("source-not-found", "source-run-not-found"):
            raise ProblemError(
                404, str(exc), type_=TYPE_NOT_FOUND, detail=exc.code,
            ) from exc
        if exc.code == "no-runs":
            raise ProblemError(
                409, str(exc), type_=TYPE_CONFLICT, detail=exc.code,
            ) from exc
        raise ProblemError(
            400, str(exc), type_=TYPE_VALIDATION, detail=exc.code,
        ) from exc
    payload = OppForkOut.model_validate(result).model_dump(mode="json")
    return JsonResponse(payload, status=201)


# ---------------------------------------------------------------------------
# Decision overrides — POST /w/{workspace_slug}/opps/{slug}/decision-overrides
# (docs/architecture/opp-workbench.md § Editing decisions in the Workbench)
# ---------------------------------------------------------------------------


def save_decision_overrides_and_return(workspace, slug: str, body) -> dict:
    """Persist the source run's buffered decision edits to
    ``<opp>/inputs/decision-overrides.yaml``. No run is created.

    The body carries no edits — the Redis buffer is the authoritative
    set. The monkeypatch target in contract tests is this module-level
    function.
    """
    from apps.opps import access
    from apps.opps.decision_overrides import save_decision_overrides
    from apps.opps.drive_cache import CachedDriveClient
    from apps.opps.drive_client import get_drive_client
    from apps.service_accounts.exceptions import ServiceAccountNotFound

    ace_folder_id = access.resolve_ace_root_folder_id(workspace)
    if ace_folder_id is None:
        raise ProblemError(404, "ACE root folder not found", type_=TYPE_NOT_FOUND)
    try:
        inner = get_drive_client(workspace=workspace)
    except ServiceAccountNotFound as exc:
        raise ProblemError(
            404, "Drive not configured", type_=TYPE_NOT_FOUND, detail=str(exc),
        ) from exc
    # bypass=True: reads go straight to Drive (we're about to write based
    # on them, so a 30s-stale listing risks clobbering a concurrent save),
    # while writes still invalidate the shared drive cache so the
    # read-side saved_overrides overlay sees the new file immediately.
    drive = CachedDriveClient(inner, bypass=True)
    return save_decision_overrides(
        drive=drive,
        ace_root_folder_id=ace_folder_id,
        workspace_slug=workspace.pk,
        opp_slug=slug,
        source_run_id=body.source_run_id,
    )


@router.post(
    "/{slug}/decision-overrides",
    response={200: dict},
    summary="Save buffered decision edits to Drive (inputs/decision-overrides.yaml)",
)
def save_decision_overrides_endpoint(
    request: HttpRequest,
    workspace_slug: Annotated[str, Path()],
    slug: Annotated[str, Path()],
    body: DecisionOverridesSaveIn,
) -> HttpResponse:
    from apps.opps.decision_overrides import DecisionOverridesError

    workspace = resolve_workspace_for(request, workspace_slug, perms.DECISIONS_WRITE)
    try:
        result = save_decision_overrides_and_return(workspace, slug, body)
    except DecisionOverridesError as exc:
        if exc.code in ("opp-not-found", "run-not-found"):
            raise ProblemError(
                404, str(exc), type_=TYPE_NOT_FOUND, detail=exc.code,
            ) from exc
        raise ProblemError(
            409, str(exc), type_=TYPE_CONFLICT, detail=exc.code,
        ) from exc
    return JsonResponse(result)


# ---------------------------------------------------------------------------
# Task 2.1.14 — GET /w/{workspace_slug}/opps/{slug}/fork/status
# ---------------------------------------------------------------------------


@router.get("/{slug}/fork/status", response=ForkProgress, summary="Fork progress")
def fork_status(
    request: HttpRequest,
    workspace_slug: Annotated[str, Path()],
    slug: Annotated[str, Path()],
    source_run_id: str = "",
) -> ForkProgress:
    """Progress of the in-flight fork on this opp.

    ``source_run_id`` is optional: omit it and you get whichever fork of
    this opp reported most recently, which is what a caller recovering
    from a hung POST wants. ``status: unknown`` means genuinely nothing
    has reported (no fork started, or its 10-minute cache entry expired)
    — it is NOT the answer while a fork is copying. See
    ``_write_fork_progress`` and ace-web#734.
    """
    from django.core.cache import cache

    from apps.opps.views_write import _fork_progress_key

    workspace = resolve_workspace_for_member(request, workspace_slug)
    key = _fork_progress_key(workspace, slug, source_run_id.strip())
    payload = cache.get(key)
    if payload is None:
        payload = {"status": "unknown"}
    return ForkProgress.model_validate(payload)


# ---------------------------------------------------------------------------
# Task 2.1.15 helpers — scorecard
# ---------------------------------------------------------------------------


def load_scorecard_for_opp(workspace, slug: str) -> dict | None:
    """Load opp-eval scorecard from Drive.

    Returns a ScorecardOut-compatible dict, an empty dict (no scorecard yet),
    or None (opp not found). The monkeypatch target in contract tests.
    """
    from apps.opps import access, drive_health
    from apps.opps.sync import load_scorecard

    ace_folder_id = access.resolve_ace_root_folder_id(workspace)
    if ace_folder_id is None:
        return None

    drive = drive_health.reading_client(workspace, bypass=True)
    try:
        sc = load_scorecard(drive, ace_folder_id=ace_folder_id, slug=slug)
    except FileNotFoundError:
        return None
    if drive.read_failures:
        # Its readers skip a verdict they can't read, which would answer "no
        # scorecard yet" — or an older one as if it were the latest.
        raise drive.read_failures[0]

    if sc.latest_verdict is None:
        return {}  # opp exists but has no scorecard yet

    v = sc.latest_verdict
    decided_at: dt.datetime
    raw_ts = v.evaluated_at or ""
    if raw_ts:
        try:
            decided_at = dt.datetime.fromisoformat(raw_ts.replace("Z", "+00:00"))
        except ValueError:
            decided_at = _EPOCH
    else:
        decided_at = _EPOCH

    # Normalise score to 0-100.
    score = v.score or 0
    if score <= 10:
        score = int(score * 10)

    verdict_str = "pass" if v.passed else "fail"

    return {
        "score": min(max(0, score), 100),
        "verdict": verdict_str,
        "rationale": v.rationale or "",
        "trend": [],
        "decided_at": decided_at,
    }


# ---------------------------------------------------------------------------
# Task 2.1.15 — GET /w/{workspace_slug}/opps/{slug}/scorecard
# ---------------------------------------------------------------------------


@router.get(
    "/{slug}/scorecard",
    summary="Opp-eval scorecard",
    openapi_extra={"x-mcp-expose": True},
)
def get_scorecard(
    request: HttpRequest,
    workspace_slug: Annotated[str, Path()],
    slug: Annotated[str, Path()],
    run_id: str | None = None,  # informational; scorecard is per-opp not per-run
) -> HttpResponse:
    workspace = resolve_workspace_for_member(request, workspace_slug)
    sc = load_scorecard_for_opp(workspace, slug)
    if sc is None:
        raise ProblemError(404, "Opp not found", type_=TYPE_NOT_FOUND)
    if not sc:
        # Opp exists but no scorecard yet — return null.
        return JsonResponse(None, safe=False)
    payload = ScorecardOut.model_validate(sc).model_dump(mode="json")
    return JsonResponse(payload)


# ---------------------------------------------------------------------------
# Task 2.1.16 helpers — gate decision
# ---------------------------------------------------------------------------


def record_gate_decision(
    workspace, slug: str, skill: str, body: GateDecisionIn, user
) -> dict:
    """Write a gate decision to run_state.yaml in Drive.

    Reads the current run_state.yaml, updates the gates: map, writes it back.
    Returns a GateOut-compatible dict. Raises FileNotFoundError when opp
    doesn't exist.

    The monkeypatch target in contract tests is this module-level function.
    """
    import yaml as _yaml

    from apps.opps import access
    from apps.opps.drive_client import get_drive_client
    from apps.opps.sync import _find_child, _find_child_folder
    from apps.service_accounts.exceptions import ServiceAccountNotFound

    ace_folder_id = access.resolve_ace_root_folder_id(workspace)
    if ace_folder_id is None:
        raise FileNotFoundError("ACE root folder not configured")

    try:
        drive = get_drive_client(workspace=workspace)
    except ServiceAccountNotFound as exc:
        raise FileNotFoundError(f"Drive not configured: {exc}") from exc

    # Find opp folder.
    opp_folder = _find_child_folder(drive.list_files(ace_folder_id), slug)
    if opp_folder is None:
        raise FileNotFoundError(f"no opp named {slug!r}")

    # Find active run folder — look for runs/<latest> or flat run_state.yaml.
    opp_children = drive.list_files(opp_folder.id)
    runs_folder = _find_child_folder(opp_children, "runs")
    state_file = None

    if runs_folder is not None:
        run_folders = sorted(
            [f for f in drive.list_files(runs_folder.id)
             if f.mime_type == "application/vnd.google-apps.folder"],
            key=lambda f: f.name, reverse=True,
        )
        if run_folders:
            state_file = _find_child(drive.list_files(run_folders[0].id), "run_state.yaml")
    else:
        state_file = _find_child(opp_children, "run_state.yaml")

    if state_file is None:
        raise FileNotFoundError(f"no run_state.yaml for opp {slug!r}")

    content = drive.get_content(state_file.id, "text/plain").content
    state = _yaml.safe_load(content) or {}
    gates = state.get("gates") or {}
    now_str = dt.datetime.now(tz=dt.UTC).isoformat()
    gates[skill] = {
        "decision": body.decision,
        "decided_by": user.email,
        "decided_at": now_str,
        "note": body.note,
    }
    state["gates"] = gates
    drive.update_file(state_file.id, _yaml.dump(state), "text/plain")

    return {
        "skill": skill,
        "decision": body.decision,
        "decided_by": user.email,
        "decided_at": dt.datetime.fromisoformat(now_str),
        "note": body.note,
    }


# ---------------------------------------------------------------------------
# Task 2.1.16 — POST /w/{workspace_slug}/opps/{slug}/gates/{skill}
# ---------------------------------------------------------------------------


@router.post("/{slug}/gates/{skill}", summary="Record gate decision")
def record_gate(
    request: HttpRequest,
    workspace_slug: Annotated[str, Path()],
    slug: Annotated[str, Path()],
    skill: Annotated[str, Path()],
    body: GateDecisionIn,
) -> HttpResponse:
    workspace = resolve_workspace_for(request, workspace_slug, perms.CONTENT_WRITE)
    try:
        gate = record_gate_decision(workspace, slug, skill, body, request.user)
    except FileNotFoundError as exc:
        raise ProblemError(
            404, "Opp not found", type_=TYPE_NOT_FOUND, detail=str(exc),
        ) from exc
    payload = GateOut.model_validate(gate).model_dump(mode="json")
    return JsonResponse(payload, status=200)


def load_run_compare(workspace, slug: str, base: str, head: str) -> dict | None:
    """Compare two runs of one opp, from the Workbench's own cached snapshots.

    Returns None when either run is missing. The snapshot loader falls back to
    the opp's latest run for an unknown run id, so the id actually loaded is
    checked — otherwise a typo in the URL would silently compare the wrong run.

    The monkeypatch target in contract tests is this module-level function.
    """
    from apps.opps.run_compare import build_run_compare

    snaps = []
    for rid in (base, head):
        snap = load_rich_opp_snapshot(workspace, slug, run_id=rid)
        if snap is None or (snap.get("current_run") or {}).get("run_id") != rid:
            return None
        snaps.append(snap)
    return build_run_compare(snaps[0], snaps[1])


# ---------------------------------------------------------------------------
# GET /w/{workspace_slug}/opps/{slug}/compare?base=<run>&head=<run>
# ---------------------------------------------------------------------------


@router.get("/{slug}/compare", response={200: dict}, summary="Compare two runs")
def compare_runs(
    request: HttpRequest,
    workspace_slug: Annotated[str, Path()],
    slug: Annotated[str, Path()],
    base: str = "",
    head: str = "",
) -> HttpResponse:
    """What the later run (``head``) did differently from the earlier (``base``).

    Leads with new decisions and new checks rather than score deltas — see
    apps/opps/run_compare.py for why scores alone tell the wrong story.
    """
    workspace = resolve_workspace_for_member(request, workspace_slug)
    if not base or not head:
        raise ProblemError(400, "Both base and head run ids are required", type_=TYPE_VALIDATION)
    if base == head:
        raise ProblemError(400, "Pick two different runs", type_=TYPE_VALIDATION)
    payload = load_run_compare(workspace, slug, base, head)
    if payload is None:
        raise ProblemError(404, "Run not found", type_=TYPE_NOT_FOUND)
    etag = compute_etag(payload)
    not_modified = maybe_not_modified(request, etag)
    if not_modified is not None:
        return not_modified
    response = JsonResponse(payload)
    response["ETag"] = etag
    return response


# ---------------------------------------------------------------------------
# Seeded run — POST /w/{workspace_slug}/opps/{slug}/actions/seeded-run
# ---------------------------------------------------------------------------


def seed_run_for_opp(workspace, slug: str, user, body: SeededRunIn) -> dict:
    """Fork the golden run into a fresh, pre-shaped run, then create a CLI
    session whose first USER turn is a **plain resume** command.

    Run shape is **structural**, not flag-driven (ace#672). We fork the golden
    into a new run whose ``run_state.yaml`` already encodes the shape — seed
    prefix (phases below ``min(only)``) ``done``/``verdict: seeded``, the listed
    ordinals ``pending``, every other phase from the fork point onward
    ``skipped`` — and the user turn is the literal ``/ace:run <slug>/<new_run_id>``
    resume. The CLI backend's resume path runs the ``pending`` phases in order,
    steps over ``skipped``, and ends when none remain, so "only 3,4,6 then stop"
    needs no flag interpretation (the headless runner ignored the old
    ``--seed-from``/``--only`` flags — that's the bug this replaces).

    The run is loop-blind; the ``/ace:iterate`` client observes its run_state.
    The golden run is validated to exist by the fork (missing → 404).

    Returns ``{session_slug, assistant_message_id, run_id, requested_by}`` —
    ``run_id`` is the new forked run the action minted; ``requested_by`` the
    human the run was started for (``apps.opps.attribution``; raises
    ``RequestedByForbidden`` for a human naming someone else).

    Before anything is forked, the owner is resolved in canopy
    (``run_dispatch.preflight_run_actor``): an owner canopy only knows as a
    contact is confined to read mode, so the run would be minted and never
    execute — that raises ``RunActorUnresolvable`` and creates nothing.

    The route spawns the headless turn driver
    against ``assistant_message_id`` to actually execute the run (no WebSocket
    client needed). Raises FileNotFoundError when the opp or golden run can't be
    resolved, ValueError for a bad ``only`` allowlist. The monkeypatch target in
    contract tests is this module-level function.
    """
    from django.db import transaction
    from django.utils import timezone

    from apps.canopy.run_dispatch import preflight_run_actor
    from apps.opps import access
    from apps.opps.attribution import resolve_requested_by
    from apps.opps.drive_client import get_drive_client
    from apps.opps.opp_forker import ForkOppError, fork_opp
    from apps.opps.skills import all_phases
    from apps.service_accounts.exceptions import ServiceAccountNotFound
    from apps.sessions.models import Message, Session

    # Attribution first: a bad requested_by is a caller error, refused before
    # anything is touched.
    requested_by = resolve_requested_by(user, body.requested_by)

    ace_folder_id = access.resolve_ace_root_folder_id(workspace)
    if ace_folder_id is None:
        raise FileNotFoundError("ACE root folder not configured")

    try:
        drive = get_drive_client(workspace=workspace)
    except ServiceAccountNotFound as exc:
        raise FileNotFoundError(f"Drive not configured: {exc}") from exc

    # Resolve the target ordinals and the phase to fork at (= the lowest one).
    run_phases = sorted({int(p) for p in body.only.split(",")})
    phases = all_phases()
    min_ordinal = run_phases[0]
    if min_ordinal < 1 or min_ordinal > len(phases):
        raise ValueError(
            f"--only ordinal {min_ordinal} out of range 1..{len(phases)}"
        )
    fork_at_phase = phases[min_ordinal - 1]

    # Preflight: refuse to mint a run canopy will never execute. The turn is
    # dispatched AS the session owner; a contact is confined to read mode, so
    # the run would sit `pending` forever behind a 202 (observed:
    # spark-facilitator/20261001-2208, canopy turn 2727e227). Checked BEFORE
    # the fork so no Drive run or Session is created.
    preflight_run_actor((getattr(user, "email", "") or "").strip())

    # Fork the golden into a fresh run, shaped for a structural resume. No
    # session here — we drive our own headless seeded-run session below.
    try:
        fork = fork_opp(
            drive=drive,
            ace_root_folder_id=ace_folder_id,
            owner=user,
            source_slug=slug,
            fork_at_phase=fork_at_phase,
            source_run_id=body.golden_run_id,
            workspace=workspace,
            mode="keep-all",
            run_phases=run_phases,
            create_session=False,
            requested_by=requested_by,
        )
    except ForkOppError as exc:
        if exc.code in ("source-not-found", "no-runs", "source-run-not-found"):
            raise FileNotFoundError(str(exc)) from exc
        raise ValueError(str(exc)) from exc

    new_run_id = fork.new_run_id
    # Plain resume — the orchestrator reads the shaped run_state.yaml. Only flag
    # is --no-evals (default on for seeded/test runs): the per-step evals don't
    # gate the run, so skipping them saves ~7 min/run of LLM grading nobody
    # reads mid-test. Pass skip_evals=false to force inline grading.
    command = f"/ace:run {slug}/{new_run_id}"
    if body.skip_evals:
        command += " --no-evals"

    with transaction.atomic():
        session = Session.create_with_owner(
            owner=user,
            title=(
                f"seeded-run: {slug}/{new_run_id} (--only {body.only})"
                + (f" — requested by {requested_by}" if requested_by else "")
            ),
            backend_kind="cli",
            status="active",
            source="web",
            opp_slug=slug,
            opp_run_id=new_run_id,
            workspace=workspace,
            requested_by=requested_by or "",
        )
        # The command goes in as a completed USER turn (run_dispatch sends the
        # last user text to canopy), with an assistant placeholder the
        # canopy turn fills in. Mirrors drafts.commit_active_draft.
        Message.objects.create(
            session=session,
            turn_index=0,
            role="user",
            sender_user=user,
            content={"text": command},
            plaintext=command,
            status="complete",
            completed_at=timezone.now(),
        )
        assistant_msg = Message.objects.create(
            session=session,
            turn_index=1,
            role="assistant",
            content={"text": ""},
            plaintext="",
            status="pending",
        )
    return {
        "session_slug": session.slug,
        "assistant_message_id": assistant_msg.id,
        "run_id": new_run_id,
        "requested_by": requested_by,
    }


@router.post(
    "/{slug}/actions/seeded-run",
    summary="Launch a first-class seeded run (headless)",
    openapi_extra={"x-mcp-expose": True},
)
def seeded_run(
    request: HttpRequest,
    workspace_slug: Annotated[str, Path()],
    slug: Annotated[str, Path()],
    body: SeededRunIn,
) -> HttpResponse:
    """Fork the golden into a fresh, pre-shaped run and start a plain resume —
    by handing the turn to canopy (``apps.canopy.run_dispatch.start_turn``).
    Run shape is structural (ace#672): the forked run's ``run_state.yaml``
    already encodes seed-prefix/target/skipped, so the seeded turn is a plain
    ``/ace:run <slug>/<run_id>`` resume, not a ``--seed-from``/``--only`` flag
    command. The session is a normal, openable, live session. Exposed as an
    MCP tool (``x-mcp-expose``). Returns 202 (the run executes asynchronously).
    """
    from apps.canopy.run_dispatch import (
        RunActorUnresolvable,
        RunActorUnverified,
        start_turn,
    )
    from apps.opps.attribution import RequestedByForbidden

    workspace = resolve_workspace_for(request, workspace_slug, perms.CONTENT_WRITE)
    try:
        result = seed_run_for_opp(workspace, slug, request.user, body)
    except RequestedByForbidden as exc:
        raise ProblemError(
            400, "requested_by must be you", type_=TYPE_VALIDATION, detail=str(exc),
            extras={"code": "requested_by_forbidden"},
        ) from exc
    except RunActorUnresolvable as exc:
        raise ProblemError(
            409,
            "Run owner cannot execute runs in canopy",
            type_=TYPE_CONFLICT,
            detail=str(exc),
            extras={"code": "run_actor_unresolvable", "email": exc.email},
        ) from exc
    except RunActorUnverified as exc:
        raise ProblemError(
            502,
            "Could not verify the run owner in canopy",
            type_=TYPE_UPSTREAM,
            detail=str(exc),
            extras={"code": "run_actor_unverified", "email": exc.email},
        ) from exc
    except FileNotFoundError as exc:
        raise ProblemError(
            404, "Opp or golden run not found", type_=TYPE_NOT_FOUND, detail=str(exc),
        ) from exc
    except ValueError as exc:
        raise ProblemError(
            404, str(exc), type_=TYPE_NOT_FOUND,
        ) from exc
    # Execute the turn: enqueue a session-targeted canopy Turn. With
    # CANOPY_RUN_EXECUTION off the run is marked failed instead (ace-web runs
    # no Claude itself).
    start_turn(result["assistant_message_id"])
    payload = SeededRunOut.model_validate({
        **result,
        "initiated_by": getattr(request.user, "email", None),
        "requested_by": result.get("requested_by"),
    }).model_dump(mode="json")
    return JsonResponse(payload, status=202)


# ---------------------------------------------------------------------------
# PovGrad library — Program design tab + start-run
# GET/PUT /w/{workspace_slug}/opps/{slug}/library-program
# POST    /w/{workspace_slug}/opps/{slug}/actions/run
# Spec: ace docs/superpowers/specs/2026-12-10-povgrad-library-app-and-ace-web-embed.md § 4
# ---------------------------------------------------------------------------

#: The canopy workspace app the Program design tab frames.
LIBRARY_APP_KEY = "povgrad-library"


def _canopy_browser_base() -> str:
    """The canopy origin the BROWSER loads the embed loader from. The public
    base when it is absolute (prod: https://canopy.dimagi.com), else the
    server-side base (dev's public base is the relative ``/canopy`` proxy,
    which cannot be a frame origin)."""
    from django.conf import settings

    public = (settings.CANOPY_PUBLIC_BASE_URL or "").rstrip("/")
    if public.startswith(("http://", "https://")):
        return public
    return (settings.CANOPY_BASE_URL or "").rstrip("/")


def library_programs_url() -> str:
    """The library app's programs list on canopy ("" when canopy is not set)."""
    from django.conf import settings

    base = _canopy_browser_base()
    return f"{base}/w/{settings.CANOPY_WORKSPACE}/apps/{LIBRARY_APP_KEY}/programs" if base else ""


def library_program_label(name: str | None, version: str | None) -> str | None:
    """``"Smallholder Seasonal v0.7"``; None when the name is not known."""
    name = (name or "").strip()
    if not name:
        return None
    return " ".join(p for p in (name, (version or "").strip()) if p)


def library_program_payload(workspace, slug: str, user) -> dict:
    from django.conf import settings

    from apps.opps.models import OppWorkspace

    row = OppWorkspace.objects.filter(workspace=workspace, slug=slug).only(
        "library_program_id", "library_program_name", "library_program_version").first()
    base = _canopy_browser_base()
    ws = settings.CANOPY_WORKSPACE
    linked = bool(row and row.library_program_id)
    name = (row.library_program_name or None) if linked else None
    version = (row.library_program_version or None) if linked else None
    return {
        "library_program_id": (row.library_program_id or None) if row else None,
        "library_program_name": name,
        "library_program_version": version,
        "library_program_label": library_program_label(name, version),
        "canopy_base_url": base,
        "canopy_app": settings.CANOPY_APP_NAME,
        "canopy_workspace": ws,
        "app_key": LIBRARY_APP_KEY,
        "library_url": library_programs_url(),
        "can_edit": perms.can(user, workspace, perms.CONTENT_WRITE),
    }


@router.get("/{slug}/library-program", summary="Get the opp's library program link")
def get_library_program(
    request: HttpRequest,
    workspace_slug: Annotated[str, Path()],
    slug: Annotated[str, Path()],
) -> HttpResponse:
    from .schemas import LibraryProgramOut

    workspace = resolve_workspace_for_member(request, workspace_slug)
    payload = LibraryProgramOut.model_validate(
        library_program_payload(workspace, slug, request.user)).model_dump(mode="json")
    return JsonResponse(payload)


@router.put("/{slug}/library-program", summary="Link the opp to a library program")
def put_library_program(
    request: HttpRequest,
    workspace_slug: Annotated[str, Path()],
    slug: Annotated[str, Path()],
    body: LibraryProgramIn,
) -> HttpResponse:
    """Whoever may edit the opp may link it (the same capability as renaming
    it). ``null`` or ``""`` unlinks."""
    from apps.opps.models import OppWorkspace

    from .schemas import LibraryProgramOut

    workspace = resolve_workspace_for(request, workspace_slug, perms.CONTENT_WRITE)
    row, _ = OppWorkspace.objects.get_or_create(
        workspace=workspace, slug=slug,
        defaults={"display_name": slug, "created_by": request.user,
                  "tenancy": dict(workspace.default_tenancy or {})},
    )
    new_id = (body.library_program_id or "").strip() or None
    fields = ["library_program_id", "updated_at"]
    if new_id != row.library_program_id:
        # The stored name belongs to the old program; the next start-run (or
        # build read) names the new one, unless the link names it now.
        row.library_program_name = None
        row.library_program_version = None
        fields += ["library_program_name", "library_program_version"]
    name = (body.library_program_name or "").strip()
    if new_id and name:
        # The library page named the program it linked (``link-program``):
        # display words only, like the name a start-run carries.
        row.library_program_name = name
        row.library_program_version = (body.library_program_version or "").strip() or None
        named = ("library_program_name", "library_program_version")
        fields += [f for f in named if f not in fields]
    row.library_program_id = new_id
    row.save(update_fields=fields)
    payload = LibraryProgramOut.model_validate(
        library_program_payload(workspace, slug, request.user)).model_dump(mode="json")
    return JsonResponse(payload)


def start_library_run(workspace, slug: str, user, body: LibraryRunIn) -> dict:
    """Do the start-run work up to (not including) dispatching the turn.

    Order: the program check and the run-actor preflight come BEFORE any Drive write,
    so a run that would be refused leaves the opp's ``inputs/`` untouched.
    Raises ``LibraryRunError`` (plain-sentence refusals),
    ``RunActorUnresolvable`` / ``RunActorUnverified``. The monkeypatch target
    in route tests is this module-level function.
    """
    from django.utils import timezone

    from apps.canopy.run_dispatch import preflight_run_actor
    from apps.opps import access
    from apps.opps.drive_client import get_drive_client
    from apps.opps.library_run import (
        RECENT_RUN_WINDOW_SECONDS,
        LibraryRunError,
        check_library_sources,
        create_run_session,
        recent_run_session,
        write_library_inputs,
    )
    from apps.opps.models import OppWorkspace
    from apps.service_accounts.exceptions import ServiceAccountNotFound

    row = OppWorkspace.objects.filter(workspace=workspace, slug=slug).first()
    linked = (row.library_program_id or "") if row else ""
    if linked and linked != body.program_id:
        linked_label = library_program_label(
            row.library_program_name, row.library_program_version)
        asked_label = library_program_label(body.program_name, body.program_version)
        raise LibraryRunError(
            409,
            f"This opp is linked to the library program "
            f"{f'{linked_label} ({linked})' if linked_label else linked}, but the page "
            f"asked to run "
            f"{f'{asked_label} ({body.program_id})' if asked_label else body.program_id}. "
            "Open the opp's own program, or change the link on the Program design tab.",
            "library_program_mismatch",
        )

    if not body.force:
        recent = recent_run_session(workspace, slug)
        if recent is not None:
            minutes = max(1, int((timezone.now() - recent.created_at).total_seconds() // 60))
            raise LibraryRunError(
                409,
                f"A build run for this opp started {minutes} minute"
                f"{'' if minutes == 1 else 's'} ago. Starting another replaces its "
                "inputs. Start another anyway?",
                "run_recently_started",
                extras={
                    "session_id": recent.slug,
                    "started_at": recent.created_at.isoformat(),
                    "window_minutes": RECENT_RUN_WINDOW_SECONDS // 60,
                },
            )

    preflight_run_actor((getattr(user, "email", "") or "").strip())

    ace_folder_id = access.resolve_ace_root_folder_id(workspace)
    if ace_folder_id is None:
        raise LibraryRunError(
            409, "This workspace has no ACE Drive folder configured.", "drive_not_configured")
    try:
        drive = get_drive_client(workspace=workspace)
    except ServiceAccountNotFound as exc:
        raise LibraryRunError(
            409, "Drive is not configured for this workspace.", "drive_not_configured",
        ) from exc

    # Before any write: every instrument source file must come from a library
    # folder (the payload names a Drive id and carries no authority).
    sources = [s.model_dump() for s in body.source_files]
    check_library_sources(drive, sources)

    written = write_library_inputs(
        drive,
        ace_root_folder_id=ace_folder_id,
        opp_slug=slug,
        program_id=body.program_id,
        library_version=body.library_version,
        documents=[d.model_dump() for d in body.documents],
        today=timezone.localdate(),
        source_files=sources,
    )

    # The page names the program it runs: keep that name with the link so the
    # tab shows it without asking canopy. An empty name keeps what is stored.
    name = (body.program_name or "").strip()
    version = (body.program_version or "").strip()
    if row is None:
        row = OppWorkspace.objects.create(
            workspace=workspace, slug=slug, display_name=slug, created_by=user,
            tenancy=dict(workspace.default_tenancy or {}),
            library_program_id=body.program_id,
            library_program_name=name or None,
            library_program_version=(version or None) if name else None,
        )
    else:
        fields = []
        if not linked:
            row.library_program_id = body.program_id
            fields.append("library_program_id")
        if name and (name, version) != (row.library_program_name or "",
                                        row.library_program_version or ""):
            row.library_program_name = name
            row.library_program_version = version or None
            fields += ["library_program_name", "library_program_version"]
        if fields:
            row.save(update_fields=[*fields, "updated_at"])

    # The opp's program files just changed: the Built-from view re-lists.
    from django.core.cache import cache

    cache.delete(library_build_files_cache_key(workspace, slug))

    label = " ".join(p for p in (body.program_name, body.program_version) if p) or body.program_id
    session, assistant = create_run_session(workspace, slug, user, program_label=label)
    return {
        "session_id": session.slug,
        "assistant_message_id": assistant.id,
        "run_url": f"/w/{workspace.slug}/opps/{slug}?view=runs",
        "documents": written.documents,
        "superseded_count": written.superseded_count,
    }


@router.post(
    "/{slug}/actions/run",
    summary="Start a run from the PovGrad content library",
)
def library_run(
    request: HttpRequest,
    workspace_slug: Annotated[str, Path()],
    slug: Annotated[str, Path()],
    body: LibraryRunIn,
) -> HttpResponse:
    """The Program design tab's ``start-run`` handler: write the library's
    generated documents into ``ACE/<opp>/inputs/`` (superseding the previous
    set), then start ``/ace:run {ws}/{slug}``. Returns 202
    ``{session_id, run_url}``. A repeated ``idempotency_key`` from the same
    person within 10 minutes returns the first result and starts nothing.
    """
    from django.core.cache import cache

    from apps.canopy.run_dispatch import (
        RunActorUnresolvable,
        RunActorUnverified,
        start_turn,
    )
    from apps.opps.library_run import (
        IDEMPOTENCY_TTL_SECONDS,
        LibraryRunError,
        idempotency_cache_key,
        opp_lock_cache_key,
    )

    from .schemas import LibraryRunOut

    workspace = resolve_workspace_for(request, workspace_slug, perms.CONTENT_WRITE)

    key = body.idempotency_key
    cache_key = idempotency_cache_key(workspace, slug, request.user, key) if key else ""
    if cache_key:
        first = cache.get(cache_key)
        if isinstance(first, dict):
            return JsonResponse(first, status=202)
        # Claim the key so a double click that lands mid-request cannot
        # start a second run.
        if not cache.add(f"{cache_key}:lock", True, timeout=IDEMPOTENCY_TTL_SECONDS):
            raise ProblemError(
                409, "This run is already starting. Wait a moment and reload the page.",
                type_=TYPE_CONFLICT, extras={"code": "run_already_starting"},
            )

    # One start per opp at a time, whatever key it carries: a reload mints a
    # new key, and the first request is still writing Drive (ace-web#991).
    opp_lock = opp_lock_cache_key(workspace, slug)
    if not cache.add(opp_lock, True, timeout=IDEMPOTENCY_TTL_SECONDS):
        if cache_key:
            cache.delete(f"{cache_key}:lock")
        raise ProblemError(
            409,
            "A build run for this opp is already starting. "
            "Wait a moment, then open the Runs tab.",
            type_=TYPE_CONFLICT, extras={"code": "run_already_starting"},
        )

    try:
        try:
            result = start_library_run(workspace, slug, request.user, body)
        except LibraryRunError as exc:
            type_ = TYPE_NOT_FOUND if exc.status == 404 else TYPE_CONFLICT
            raise ProblemError(
                exc.status, exc.message, type_=type_, detail=exc.message,
                extras={"code": exc.code, **exc.extras},
            ) from exc
        except RunActorUnresolvable as exc:
            raise ProblemError(
                409, "You cannot start runs: canopy knows you only as a contact.",
                type_=TYPE_CONFLICT, detail=str(exc),
                extras={"code": "run_actor_unresolvable", "email": exc.email},
            ) from exc
        except RunActorUnverified as exc:
            raise ProblemError(
                502, "Could not check with canopy that you can start runs. Try again shortly.",
                type_=TYPE_UPSTREAM, detail=str(exc),
                extras={"code": "run_actor_unverified", "email": exc.email},
            ) from exc

        start_turn(result["assistant_message_id"])
        payload = LibraryRunOut.model_validate(
            {k: v for k, v in result.items() if k != "assistant_message_id"},
        ).model_dump(mode="json")
        if cache_key:
            cache.set(cache_key, payload, timeout=IDEMPOTENCY_TTL_SECONDS)
        return JsonResponse(payload, status=202)
    finally:
        cache.delete(opp_lock)
        if cache_key:
            cache.delete(f"{cache_key}:lock")


# ---------------------------------------------------------------------------
# GET /w/{workspace_slug}/opps/{slug}/library-build[?run_id=]
# What a run was built from (or what the next run reads). apps/opps/library_build.py
# ---------------------------------------------------------------------------

#: The program files under an opp's inputs change only when someone starts a
#: library run (which drops this key), so a short TTL just bounds staleness
#: from writes made outside ace-web.
LIBRARY_BUILD_FILES_TTL = 120
#: A program file's id + modifiedTime pins its bytes: summaries keep a day.
LIBRARY_BUILD_SUMMARY_TTL = 24 * 60 * 60


def library_build_files_cache_key(workspace, slug: str) -> str:
    # v2: ProgramFile gained created_time (a cached v1 instance lacks it).
    return f"ace:library-build:v2:files:{workspace.pk}:{slug}"


def load_library_build(workspace, slug: str, run_id: str | None) -> dict:
    """The ``LibraryBuildOut`` payload. The monkeypatch target in route tests."""
    from django.core.cache import cache

    from apps.opps import access
    from apps.opps import library_build as lb
    from apps.opps.drive_cache import CachedDriveClient
    from apps.opps.drive_client import get_drive_client
    from apps.service_accounts.exceptions import ServiceAccountNotFound

    ace_folder_id = access.resolve_ace_root_folder_id(workspace)
    if ace_folder_id is None:
        return lb.not_found(run_id, "This workspace has no ACE Drive folder configured.")
    try:
        drive = CachedDriveClient(get_drive_client(workspace=workspace), bypass=False)
    except ServiceAccountNotFound:
        return lb.not_found(run_id, "Drive is not configured for this workspace.")

    files_key = library_build_files_cache_key(workspace, slug)
    files = cache.get(files_key)
    if files is None:
        try:
            files = lb.find_program_files(drive, ace_root_folder_id=ace_folder_id, opp_slug=slug)
        except FileNotFoundError as exc:
            raise ProblemError(
                404, f"No opp named {slug!r}", type_=TYPE_NOT_FOUND) from exc
        cache.set(files_key, files, timeout=LIBRARY_BUILD_FILES_TTL)

    if run_id:
        start = lb.run_start_from_id(run_id) or lb.run_started_at(
            drive, ace_root_folder_id=ace_folder_id, opp_slug=slug, run_id=run_id)
        if start is None:
            return lb.not_found(run_id, "This run's start time could not be read.")
        chosen = lb.pick_for_run(files, start)
        if chosen is None:
            return lb.not_found(
                run_id, "This run was not built from a program in the content library.")
    else:
        chosen = lb.pick_current(files)
        if chosen is None:
            return lb.not_found(
                None, "No build has been started from the content library for this opp yet.")

    summary_key = f"ace:library-build:v1:summary:{chosen.id}:{chosen.modified_time or ''}"
    summary = cache.get(summary_key)
    if summary is None:
        try:
            summary = lb.read_program(drive, chosen)
        except ValueError:
            log.warning("library-build: unreadable program file %s", chosen.id, exc_info=True)
            return lb.not_found(run_id, f"The program file {chosen.name} could not be read.")
        cache.set(summary_key, summary, timeout=LIBRARY_BUILD_SUMMARY_TTL)

    if not run_id:
        remember_library_program_name(workspace, slug, summary.get("program") or {})
    return lb.build_payload(chosen, summary, run_id=run_id, library_url=library_programs_url())


def remember_library_program_name(workspace, slug: str, program: dict) -> None:
    """Backfill the linked program's name from the current build's program
    file (rows linked before ace-web kept the name). Only when the file is
    the linked program's and the row has no name yet; never raises."""
    from django.db.models import Q

    from apps.opps.models import OppWorkspace

    key = str(program.get("key") or "")
    name = str(program.get("name") or "").strip()
    if not key or not name:
        return
    try:
        OppWorkspace.objects.filter(
            workspace=workspace, slug=slug, library_program_id=key,
        ).filter(
            Q(library_program_name__isnull=True) | Q(library_program_name=""),
        ).update(
            library_program_name=name,
            library_program_version=str(program.get("version") or "").strip() or None,
        )
    except Exception:  # noqa: BLE001 — a display nicety; the build view must not fail
        log.warning("library-build: could not remember program name for %s", slug,
                    exc_info=True)


@router.get(
    "/{slug}/library-build",
    response=LibraryBuildOut,
    summary="The library program a run was built from",
)
def get_library_build(
    request: HttpRequest,
    workspace_slug: Annotated[str, Path()],
    slug: Annotated[str, Path()],
    run_id: Annotated[str | None, Query()] = None,
) -> LibraryBuildOut:
    """Without ``run_id``: the program in the opp's current ``inputs/`` — what
    the latest library build used and the next run reads. With ``run_id``: the
    newest library program written by the time that run started (its id is
    its UTC start), wherever a later build has since moved it. ``found:
    false`` with a plain ``reason`` when there is none."""
    workspace = resolve_workspace_for_member(request, workspace_slug)
    rid = (run_id or "").strip() or None
    return LibraryBuildOut.model_validate(load_library_build(workspace, slug, rid))


# ---------------------------------------------------------------------------
# Task 2.1.19 helpers — health probe
# ---------------------------------------------------------------------------


def probe_opp_health(workspace, slug: str) -> dict:
    """Probe Drive reachability for this opp.

    Returns an OppHealthOut-compatible dict with reachable=True/False.
    Non-member workspaces are rejected upstream; this only surfaces
    Drive errors.

    The monkeypatch target in contract tests is this module-level function.
    """
    from apps.opps import access
    from apps.opps.drive_client import get_drive_client
    from apps.service_accounts.exceptions import ServiceAccountNotFound

    now = dt.datetime.now(tz=dt.UTC)
    ace_folder_id = access.resolve_ace_root_folder_id(workspace)
    if ace_folder_id is None:
        return {"reachable": False, "last_checked_at": now, "error": "no drive root configured"}

    try:
        drive = get_drive_client(workspace=workspace)
        drive.list_files(ace_folder_id)
        return {"reachable": True, "last_checked_at": now, "error": None}
    except ServiceAccountNotFound as exc:
        return {"reachable": False, "last_checked_at": now, "error": str(exc)}
    except Exception as exc:  # noqa: BLE001
        return {"reachable": False, "last_checked_at": now, "error": str(exc)}


# ---------------------------------------------------------------------------
# Task 2.1.19 — GET /w/{workspace_slug}/opps/{slug}/health
# ---------------------------------------------------------------------------


@router.get("/{slug}/health", response=OppHealthOut, summary="Drive health probe")
def opp_health(
    request: HttpRequest,
    workspace_slug: Annotated[str, Path()],
    slug: Annotated[str, Path()],
) -> OppHealthOut:
    workspace = resolve_workspace_for_member(request, workspace_slug)
    result = probe_opp_health(workspace, slug)
    return OppHealthOut.model_validate(result)


# ---------------------------------------------------------------------------
# Task 2.1.20 helpers — snapshot cache invalidate
# ---------------------------------------------------------------------------


def invalidate_opp_snapshot_cache(workspace) -> None:
    """Clear all cached snapshots for this workspace.

    The monkeypatch target in contract tests is this module-level function.
    """
    from apps.opps.snapshot_cache import clear_workspace
    clear_workspace(workspace.pk)


# ---------------------------------------------------------------------------
# Task 2.1.20 — POST /w/{workspace_slug}/opps/{slug}/snapshot/invalidate
# ---------------------------------------------------------------------------


@router.post("/{slug}/snapshot/invalidate", summary="Invalidate snapshot cache (admin)")
def invalidate_snapshot(
    request: HttpRequest,
    workspace_slug: Annotated[str, Path()],
    slug: Annotated[str, Path()],
) -> HttpResponse:
    workspace = resolve_workspace_for_member(request, workspace_slug)
    require_write_global(request)
    invalidate_opp_snapshot_cache(workspace)
    return HttpResponse(status=204)


# ---------------------------------------------------------------------------
# Public per-run summary — restored from legacy DRF (deleted in Phase 5)
# Mounted under /api/opps/public/ at the top level (see apps/api/api.py).
# ---------------------------------------------------------------------------


public_summary_router = Router(auth=None, tags=["opps-public"])


class SummaryViewer(NamedTuple):
    """Who is reading a run summary — three separate questions, not one."""

    #: A signed-in member of this workspace, of any role.
    is_member: bool
    #: PRESENTATION: draw the partner view (``summary.team_view`` not held).
    plain: bool
    #: ACCESS: may confirm, change and comment on decisions
    #: (``decisions.write`` — editor and above; ``_member_reviewer``).
    can_write: bool


def _summary_viewer(request: HttpRequest, workspace: str) -> SummaryViewer:
    """The run summary's reader, decided by CAPABILITY
    (``apps/workspaces/permissions.py``), never by role name.

    * ``plain`` is PRESENTATION — ``summary.team_view`` (admin and owner) gets
      run ids, grader logs and lineage history; everyone else — editors,
      viewers and non-members — gets the partner view: orientation block,
      plain deep QA, lineage in plain words (owner decision 2026-10-07; PR
      #883 drew the same line one role lower).
    * ``can_write`` is ACCESS — ``decisions.write`` (editor and above) may
      confirm, change and comment. A viewer is read-only, as in canopy-web.
    """
    from apps.workspaces import permissions as perms

    role = perms.role_for(request.user, workspace)
    if role is None:
        return SummaryViewer(is_member=False, plain=True, can_write=False)
    return SummaryViewer(
        is_member=True,
        plain=not perms.role_allows(role, perms.SUMMARY_TEAM_VIEW),
        can_write=perms.role_allows(role, perms.DECISIONS_WRITE),
    )


#: Every variant of the summary payload, as ``(is_member, plain, can_write)``.
_SUMMARY_VARIANTS = (
    (True, False, True),   # team: admin / owner
    (True, True, True),    # partner, may write: editor
    (True, True, False),   # partner, read-only: viewer
    (False, True, False),  # public: not a member
)


def _summary_cache_key(
    workspace: str, slug: str, run_id: str, *, is_member: bool, plain: bool | None = None,
    can_write: bool | None = None,
) -> str:
    """Cache key for one variant of the public summary payload.

    Four variants, cached separately (``_SUMMARY_VARIANTS``): ``team`` (admin /
    owner), ``partner`` (editor — partner view, may write), ``partner-ro``
    (viewer — partner view, read-only) and ``public`` (not a member). Shared by
    the read path and by every write that must invalidate it — a reaction that
    doesn't show up for 60 seconds reads as a lost comment.

    The variants differ in payload, not just in ``viewer``: ``team`` alone
    carries claim ``evidence``; every MEMBER variant (team, partner,
    partner-ro) carries private review ledgers and ``public`` does not
    (``summary._read_feedback`` — membership, owner decision 2026-10-08). So
    ``is_member`` must stay in the key. v6: v5 member-partner payloads were
    built without private ledgers.
    """
    if plain is None:
        plain = not is_member
    if can_write is None:
        can_write = is_member
    if not is_member:
        variant = "public"
    elif not plain:
        variant = "team"
    else:
        variant = "partner" if can_write else "partner-ro"
    return f"opp-summary:v6:{variant}:{workspace}:{slug}:{run_id}"


def _invalidate_summary_cache(workspace: str, slug: str, run_id: str) -> None:
    from django.core.cache import cache as _cache

    for member, plain, can_write in _SUMMARY_VARIANTS:
        _cache.delete(
            _summary_cache_key(workspace, slug, run_id, is_member=member, plain=plain,
                               can_write=can_write)
        )


#: Per-IP ceiling on ANONYMOUS reads of the public run pages (summary and
#: lineage together). A page view costs two reads; this is far beyond what a
#: room full of reviewers behind one NAT does, and stops a script walking
#: guessable run ids. Signed-in callers — people and agents with a PAT — are
#: never limited here.
PUBLIC_READ_LIMIT = 600
PUBLIC_READ_WINDOW = 10 * 60


def _public_read_caller(request: HttpRequest) -> bool:
    """True for a signed-in caller. An anonymous one spends the per-IP read
    budget, and gets a 429 when it is gone (fail-open on cache trouble)."""
    from apps.common.rate_limit import allow, client_ip

    if getattr(request.user, "is_authenticated", False):
        return True
    if not allow(
        f"public-read:{client_ip(request)}",
        limit=PUBLIC_READ_LIMIT,
        window_seconds=PUBLIC_READ_WINDOW,
    ):
        raise ProblemError(
            429, "Too many requests", detail="Give it a few minutes and reload the page.",
        )
    return False


@public_summary_router.get(
    "/public/{workspace}/{slug}/runs/{run_id}/summary",
    response={200: dict},
    summary="Public per-run summary (no auth, stakeholder-facing)",
)
def public_opp_summary(
    request: HttpRequest,
    workspace: Annotated[str, Path()],
    slug: Annotated[str, Path()],
    run_id: Annotated[str, Path()],
) -> HttpResponse:
    """Stakeholder-facing per-run summary. AllowAny because share links
    are meant to circulate. Workspace + slug + run_id all in the URL —
    no leak-prevention 404 differentiation here, the URL is the secret.

    Every link is served to everyone, each one declaring its own
    ``access`` (``public`` / ``admin``). The requester is echoed back as
    ``viewer.is_member`` (may write) and ``viewer.plain`` (gets the partner
    view — see ``_summary_viewer``); ``plain`` decides whether the page
    draws the ``admin only`` tag next to a gated link. The three variants
    are cached under their own keys so the 60s cache can't serve one to
    another.

    Cached 60 seconds in the Django cache to absorb refresh storms.
    Anonymous reads are rate-limited per IP; ``?force=1`` (skip the Drive
    cache) is honoured only for a signed-in caller.
    """
    from django.core.cache import cache as _cache

    signed_in = _public_read_caller(request)

    # A released clone can take over this run's public link (release step 3):
    # 307 to the clone's summary API. The page follows the redirect and moves
    # its own address to the clone (OppSummaryPage), so the payload contract
    # is unchanged.
    from apps.opps import drive_health
    from apps.opps.clone_api import forwarded_summary_target
    from apps.opps.summary import build_summary_payload
    from apps.workspaces.models import Workspace

    forward = forwarded_summary_target(workspace, slug, run_id)
    if forward is not None:
        from urllib.parse import quote

        from django.conf import settings as dj_settings
        from django.http import HttpResponseRedirect

        prefix = (getattr(dj_settings, "FORCE_SCRIPT_NAME", "") or "").rstrip("/")
        f_ws, f_slug, f_run = (quote(x, safe="") for x in forward)
        resp = HttpResponseRedirect(
            f"{prefix}/api/opps/public/{f_ws}/{f_slug}/runs/{f_run}/summary"
        )
        # 307, uncacheable — NOT a permanent 308. Forwarding is switchable
        # (`forward_source: false`), and a browser may cache a 308 with no
        # expiry, so turning it off would never reach anyone who had already
        # followed it.
        resp.status_code = 307
        resp["Cache-Control"] = "no-store"
        return resp

    is_member, plain, can_write = _summary_viewer(request, workspace)
    cache_key = _summary_cache_key(workspace, slug, run_id, is_member=is_member, plain=plain,
                                   can_write=can_write)
    cached = _cache.get(cache_key)
    if cached is not None:
        return JsonResponse(cached)

    try:
        ws = Workspace.objects.get(slug=workspace)
    except Workspace.DoesNotExist as exc:
        raise ProblemError(404, "Not found", type_=TYPE_NOT_FOUND) from exc
    if not ws.drive_root_folder_id:
        raise ProblemError(404, "Not found", type_=TYPE_NOT_FOUND)

    client = drive_health.reading_client(
        ws, bypass=signed_in and request.GET.get("force") == "1",
    )

    payload = build_summary_payload(
        client, workspace=ws, opp_slug=slug, run_id=run_id,
        viewer_is_member=is_member,
        viewer_plain=plain,
        viewer_can_write=can_write,
        tenancy=_opp_tenancy(ws, slug),
    )
    if payload is None:
        raise ProblemError(404, "Not found", type_=TYPE_NOT_FOUND)

    if not drive_health.note_partial(f"summary of {slug}/{run_id}", client):
        _cache.set(cache_key, payload, timeout=60)
    return JsonResponse(payload)


# ---------------------------------------------------------------------------
# Decision lineage — how this run's decisions evolved across earlier runs.
# ---------------------------------------------------------------------------

#: Seconds the viewer-independent lineage core is cached. It reads one
#: decisions.yaml per run of the chain (and, for ``scope=opp``, per run of the
#: opp), through CachedDriveClient; the runs behind the head almost never
#: change, so this mostly absorbs a refresh storm, like the summary's 60s.
LINEAGE_CACHE_SECONDS = 120


def _lineage_cache_key(workspace: str, slug: str, run_id: str, scope: str) -> str:
    return f"opp-lineage:v3:{scope}:{workspace}:{slug}:{run_id}"


@public_summary_router.get(
    "/public/{workspace}/{slug}/runs/{run_id}/lineage",
    response={200: dict},
    summary="Decision lineage of a run: where each decision came from",
)
def public_decision_lineage(
    request: HttpRequest,
    workspace: Annotated[str, Path()],
    slug: Annotated[str, Path()],
    run_id: Annotated[str, Path()],
    scope: Annotated[str, Query()] = "lineage",
) -> HttpResponse:
    """The run's lineage chain (the run it was forked / seeded / cloned from,
    and so on back), and for every live decision row its origin — ``new`` /
    ``decided`` / ``carried`` / ``changed`` / ``reaffirmed`` / ``human`` — plus, for
    members, its value in each earlier run (``apps/opps/decision_lineage``).

    Served on the public path because the public run summary renders it, the
    way it renders the summary: anyone with the link reads the strip and the
    badges in plain words; a signed-in member of this workspace additionally
    gets run ids, the per-decision history, ``scope=opp`` (every run of the
    opp, not just the chain), and links — but only into workspaces they are a
    member of. A clone's source run in another workspace is a label otherwise.
    "Member" there means an owner or editor: a ``viewer``-role member is a
    partner reviewer and gets the plain shape (``_summary_viewer``).
    Anonymous reads are rate-limited per IP; ``?force=1`` (skip the caches)
    is honoured only for a signed-in caller.
    """
    from django.core.cache import cache as _cache

    from apps.opps import drive_health
    from apps.opps.decision_lineage import (
        build_lineage,
        load_chain,
        load_opp_runs,
        shape_for_viewer,
    )
    from apps.opps.drive_client import DriveUnreadable
    from apps.workspaces.models import Workspace, WorkspaceMembership

    signed_in = _public_read_caller(request)
    accessible: set[str] = set()
    if signed_in:
        accessible = set(
            WorkspaceMembership.objects.filter(user=request.user)
            .values_list("workspace__slug", flat=True)
        )
    is_member, plain, _can_write = _summary_viewer(request, workspace)
    # Run ids, per-decision history and ``scope=opp`` are the TEAM view; a
    # ``viewer``-role member is a partner reviewer and reads it in plain
    # words, like an outsider.
    if scope not in ("lineage", "opp") or plain:
        scope = "lineage"

    try:
        head_ws = Workspace.objects.get(slug=workspace)
    except Workspace.DoesNotExist as exc:
        raise ProblemError(404, "Not found", type_=TYPE_NOT_FOUND) from exc
    if not head_ws.drive_root_folder_id:
        raise ProblemError(404, "Not found", type_=TYPE_NOT_FOUND)

    bypass = signed_in and request.GET.get("force") == "1"
    key = _lineage_cache_key(workspace, slug, run_id, scope)
    core = None if bypass else _cache.get(key)
    if core is None:
        def drive_for(ws_slug: str):
            ws = head_ws if ws_slug == workspace else (
                Workspace.objects.filter(slug=ws_slug).first()
            )
            if ws is None or not ws.drive_root_folder_id:
                return None
            try:
                client = drive_health.reading_client(ws, bypass=bypass)
            except DriveUnreadable as exc:
                failed.append(exc)  # the reader catches whatever this raises
                raise
            clients.append(client)
            return client, ws.drive_root_folder_id

        clients: list = []
        failed: list[DriveUnreadable] = []
        chain = load_chain(drive_for, workspace=workspace, opp=slug, run_id=run_id)
        others = load_opp_runs(drive_for, chain) if scope == "opp" else None
        for client in clients:
            failed.extend(client.read_failures)
        if failed:
            # A chain with a hole in it says "new here" about a decision that
            # was carried over. No history beats a wrong one.
            raise failed[0]
        if not chain or not chain[0].readable:
            raise ProblemError(404, "Not found", type_=TYPE_NOT_FOUND)
        core = {**build_lineage(chain, others), "scope": scope}
        _cache.set(key, core, timeout=LINEAGE_CACHE_SECONDS)

    from django.conf import settings as dj_settings

    script_name = (getattr(dj_settings, "FORCE_SCRIPT_NAME", "") or "").rstrip("/")
    return JsonResponse(
        shape_for_viewer(
            core, member=is_member, plain=plain, accessible=accessible,
            script_name=script_name,
        )
    )


# ---------------------------------------------------------------------------
# Public decision reactions — the write half of the public review surface.
# ---------------------------------------------------------------------------

#: Per-IP ceilings, shared across EVERY public write on this page
#: (comments and decision edits draw on one budget — two endpoints with
#: separate budgets is just double the budget). Raised from the
#: comments-only 8/10min when editing landed: a reviewer working through
#: the flagged rows plus a pass over the 42-row log plausibly makes
#: 10-20 writes in one sitting, and a limit that stops a real reviewer
#: mid-review is the barrier this surface exists to remove. Still
#: bounded, and still only one of four ceilings.
PUBLIC_WRITE_BURST_LIMIT = 20
PUBLIC_WRITE_BURST_WINDOW = 10 * 60
PUBLIC_WRITE_DAILY_LIMIT = 100
PUBLIC_WRITE_DAILY_WINDOW = 24 * 60 * 60


def _enforce_public_write_budget(request: HttpRequest) -> None:
    """Per-IP burst + per-day ceiling on the public write surfaces.

    Fail-open (see ``apps.common.rate_limit.allow``) — a Redis blip must
    not lock a real reviewer out of a page whose entire purpose is being
    easy to respond on. Keyed on ``client_ip`` (the address the ALB saw);
    the per-record and per-run ceilings hold regardless.
    """
    from apps.common.rate_limit import allow, client_ip

    ip = client_ip(request)
    if not allow(
        f"public-write:burst:{ip}",
        limit=PUBLIC_WRITE_BURST_LIMIT,
        window_seconds=PUBLIC_WRITE_BURST_WINDOW,
    ) or not allow(
        f"public-write:day:{ip}",
        limit=PUBLIC_WRITE_DAILY_LIMIT,
        window_seconds=PUBLIC_WRITE_DAILY_WINDOW,
    ):
        raise ProblemError(
            429,
            "Too many changes",
            detail="Give it a few minutes before sending another change.",
        )


def _public_run_folders(drive, ws, slug: str, run_id: str):
    """``(opp_folder, run_folder)`` for a public write, or a 404.

    Same posture as the summary read: workspace + slug + run_id are all
    in the URL and the URL is the secret, so there is no leak-prevention
    differentiation to make here.
    """
    from apps.opps.sync import _find_child_folder

    opp_folder = _find_child_folder(drive.list_files(ws.drive_root_folder_id), slug)
    if opp_folder is None:
        raise ProblemError(404, "Not found", type_=TYPE_NOT_FOUND)
    runs_folder = _find_child_folder(drive.list_files(opp_folder.id), "runs")
    run_folder = (
        _find_child_folder(drive.list_files(runs_folder.id), run_id)
        if runs_folder is not None
        else None
    )
    if run_folder is None:
        raise ProblemError(404, "Not found", type_=TYPE_NOT_FOUND)
    return opp_folder, run_folder


def _public_write_drive(ws):
    """Drive client for a public write.

    ``bypass=True``: reads skip the 30s Drive TTL cache (a write must not
    decide against a stale folder listing) while writes still invalidate
    it — otherwise the summary read that follows would serve a cached
    listing without what we just wrote, and the change would look lost
    for half a minute.
    """
    from apps.opps.drive_cache import CachedDriveClient
    from apps.opps.drive_client import get_drive_client
    from apps.service_accounts.exceptions import ServiceAccountNotFound

    try:
        return CachedDriveClient(get_drive_client(workspace=ws), bypass=True)
    except ServiceAccountNotFound as exc:
        raise ProblemError(500, "Drive not configured", detail=str(exc)) from exc


def _opp_tenancy(ws, slug: str) -> dict:
    """The opp's tenancy, resolved the way ``GET …/tenancy`` resolves it: the
    opp's own row, else the workspace default. Decides which summary links
    a released reviewer can open (``summary.py`` § link access)."""
    from apps.opps import tenancy as tenancy_mod
    from apps.opps.models import OppWorkspace

    row = OppWorkspace.objects.filter(workspace=ws, slug=slug).only("tenancy").first()
    raw = row.tenancy if row is not None else getattr(ws, "default_tenancy", None)
    try:
        return tenancy_mod.clean(raw)
    except Exception:  # noqa: BLE001 — a malformed stored tenancy reads as unknown
        log.warning("summary: tenancy for %s/%s unreadable; links read internal",
                    ws.slug, slug)
        return {}


def _member_reviewer(request: HttpRequest, workspace: str):
    """The signed-in workspace MEMBER making a write on the run summary.

    Every write on the summary — changing a decision, confirming one,
    commenting on one — needs a signed-in ace-web account that is a member
    of the workspace (Jonathan, 2026-10-03: "no anonymous editing at all").
    Anyone may still READ the summary; only the write paths are gated, and
    they are gated HERE, server-side, not just hidden in the UI:

    * no session → **401** (the page offers "Sign in to edit");
    * signed in but the request fails Django's CSRF check → **403** — the
      endpoints are ``csrf_exempt`` at the router, so the token is what
      stops a third-party page filing a change under a member's name;
    * signed in, not a member of this workspace → **403**;
    * a member whose role lacks ``decisions.write`` (a ``viewer``) → **403**
      "Your role in this workspace can view but not change decisions." —
      viewers are read-only, as in canopy-web (owner decision 2026-10-07).

    The returned ``Reviewer`` is always ``verified`` — the identity on the
    row and in the feedback ledger is the session's, never a typed name.
    See docs/architecture/public-summary.md § Writes.
    """
    from apps.opps.public_input import Reviewer, collapse, session_identity_is_trustworthy
    from apps.workspaces import permissions as perms

    user = getattr(request, "user", None)
    if user is None or not getattr(user, "is_authenticated", False):
        raise ProblemError(
            401, "Sign in to edit", type_=TYPE_AUTH,
            detail="Sign in with an account in this workspace to change, confirm "
                   "or comment on decisions.",
        )
    if not session_identity_is_trustworthy(request):
        raise ProblemError(
            403, "Request not verified", type_=TYPE_FORBIDDEN,
            detail="Reload the page and try again.",
        )
    role = perms.role_for(user, workspace)
    if role is None:
        raise ProblemError(
            403, "Not a member of this workspace", type_=TYPE_FORBIDDEN,
            detail="Only members of this workspace can change, confirm or comment "
                   "on its decisions.",
        )
    if not perms.role_allows(role, perms.DECISIONS_WRITE):
        raise ProblemError(
            403, "Your role in this workspace can view but not change decisions.",
            type_=TYPE_FORBIDDEN,
            detail="Your role in this workspace can view but not change decisions.",
        )
    email = collapse(getattr(user, "email", "") or "")
    name = collapse(getattr(user, "display_name", "") or "") or email
    return Reviewer(email=email, name=name, verified=True)


def _public_workspace(workspace: str):
    from apps.workspaces.models import Workspace

    try:
        ws = Workspace.objects.get(slug=workspace)
    except Workspace.DoesNotExist as exc:
        raise ProblemError(404, "Not found", type_=TYPE_NOT_FOUND) from exc
    if not ws.drive_root_folder_id:
        raise ProblemError(404, "Not found", type_=TYPE_NOT_FOUND)
    return ws


@public_summary_router.post(
    "/public/{workspace}/{slug}/runs/{run_id}/decisions/{decision_id}/edit",
    response={200: DecisionEditOut},
    summary="Change one decision's answer from the public run summary",
)
def public_decision_edit(
    request: HttpRequest,
    workspace: Annotated[str, Path()],
    slug: Annotated[str, Path()],
    run_id: Annotated[str, Path()],
    decision_id: Annotated[str, Path()],
    body: DecisionEditIn,
) -> HttpResponse:
    """Change (or, with ``confirm``, confirm) one decision's value in place.

    **Members only** (Jonathan, 2026-10-03: "no anonymous editing at all").
    Anyone may read the summary; writing needs a signed-in account in this
    workspace — 401 without a session, 403 for a non-member or a request
    that fails CSRF. See ``_member_reviewer``. The identity on the row is
    always the session's (``decided_by_verified: true``).

    It writes the SAME store the Workbench's editor writes
    (``<opp>/inputs/decision-overrides.yaml``, read by the plugin's
    ``decisions_append_rows`` at the decisions write boundary), through
    the same merge and the same serializer.

    Refusals: a ``decision_id`` the run's ``decisions.yaml`` does not
    carry is refused, not stored (the override would be unroutable). HTML
    is refused rather than mangled. Lengths are capped before any Drive
    round-trip.
    """
    from apps.opps.decision_overrides import (
        DecisionOverridesError,
        apply_decision_edit,
    )
    from apps.opps.public_input import PublicInputRejected

    reviewer = _member_reviewer(request, workspace)
    _enforce_public_write_budget(request)
    ws = _public_workspace(workspace)
    drive = _public_write_drive(ws)
    _public_run_folders(drive, ws, slug, run_id)

    try:
        result = apply_decision_edit(
            drive,
            ace_root_folder_id=ws.drive_root_folder_id,
            opp_slug=slug,
            source_run_id=run_id,
            decision_id=decision_id,
            value=body.value,
            reasoning=body.reasoning or "",
            reviewer=reviewer,
            confirm=body.confirm,
        )
    except PublicInputRejected as exc:
        raise ProblemError(
            400, "Change not recorded", type_=TYPE_VALIDATION, detail=str(exc),
        ) from exc
    except DecisionOverridesError as exc:
        status = 404 if exc.code in ("decision-not-found", "opp-not-found",
                                     "run-not-found") else 400
        raise ProblemError(
            status,
            "Change not recorded",
            type_=TYPE_NOT_FOUND if status == 404 else TYPE_VALIDATION,
            detail=str(exc),
        ) from exc

    _invalidate_summary_cache(workspace, slug, run_id)
    projected = dict(result["row"] or {})
    payload = DecisionEditOut.model_validate({
        "decision_id": decision_id, **projected,
    }).model_dump(mode="json")
    return JsonResponse(payload)




@public_summary_router.post(
    "/public/{workspace}/{slug}/runs/{run_id}/decisions/{decision_id}/reactions",
    response={201: DecisionReactionOut},
    summary="Comment on one decision from the public run summary (members only)",
)
def public_decision_reaction(
    request: HttpRequest,
    workspace: Annotated[str, Path()],
    slug: Annotated[str, Path()],
    run_id: Annotated[str, Path()],
    decision_id: Annotated[str, Path()],
    body: DecisionReactionIn,
) -> HttpResponse:
    """Record a workspace member's reaction to ONE decision row.

    Same URL family as the summary, but unlike reading it, writing is
    **members only**: ``_member_reviewer`` requires a signed-in member whose
    role has ``decisions.write`` (401 signed out, 403 otherwise), and the
    reviewer on the record is the session's identity, never a typed name.

    The reaction lands as a feedback-ledger record in Drive
    (``ACE/<opp>/feedback/<YYYYMMDD>-public-<reviewer>.yaml``), which is
    the store the ACE plugin's ``skills/feedback-ledger`` already reads —
    see ``apps.opps.reactions`` for why this is neither the gates
    endpoint nor ``decision-overrides.yaml``.

    Writes are bounded on four axes: a per-IP burst window, a per-IP day,
    a per-record item ceiling, and a per-run item ceiling. Body length
    caps are enforced twice — by the schema before any Drive call, and by
    the writer.
    """
    from apps.opps.reactions import ReactionRejected, submit_decision_reaction

    reviewer = _member_reviewer(request, workspace)
    _enforce_public_write_budget(request)
    ws = _public_workspace(workspace)
    drive = _public_write_drive(ws)
    opp_folder, run_folder = _public_run_folders(drive, ws, slug, run_id)

    summary_url = request.build_absolute_uri(
        f"/ace/opps/{workspace}/{slug}/runs/{run_id}/summary?tab=decisions"
    )
    try:
        result = submit_decision_reaction(
            drive=drive,
            opp_folder_id=opp_folder.id,
            run_folder_id=run_folder.id,
            run_id=run_id,
            decision_id=decision_id,
            reviewer=reviewer.name,
            reviewer_email=reviewer.email or None,
            comment=body.comment,
            artifact_url=summary_url,
        )
    except ReactionRejected as exc:
        status = {"not-found": 404, "too-many": 429}.get(exc.code, 400)
        raise ProblemError(
            status,
            "Comment not recorded",
            type_=TYPE_NOT_FOUND if status == 404 else TYPE_VALIDATION,
            detail=str(exc),
        ) from exc

    _invalidate_summary_cache(workspace, slug, run_id)
    payload = DecisionReactionOut.model_validate(
        {**result, "decision_id": decision_id}
    ).model_dump(mode="json")
    return JsonResponse(payload, status=201)


# ---------------------------------------------------------------------------
# Cross-opp compare — restored from legacy DRF (deleted in Phase 5).
# Frontend OppComparePage at /w/<ws>/opps/compare/<a>/<b> calls this.
# Distinct from the within-opp /opps/{slug}/compare which compares
# multiple RUNS of the same opp.
# ---------------------------------------------------------------------------


@router.get(
    "/cross-compare/{slug_a}/{slug_b}",
    response={200: dict},
    summary="Side-by-side comparison of two opps in the same workspace",
)
def cross_opp_compare(
    request: HttpRequest,
    workspace_slug: Annotated[str, Path()],
    slug_a: Annotated[str, Path()],
    slug_b: Annotated[str, Path()],
) -> HttpResponse:
    """Returns both OppSnapshots + a small summary with eval-score delta.
    Used by the cross-opp compare page (frontend OppComparePage)."""
    from apps.opps import access
    from apps.opps.drive_cache import CachedDriveClient
    from apps.opps.drive_client import get_drive_client
    from apps.opps.serializers import serialize_opp_snapshot
    from apps.opps.sync import load_opp, load_opp_card_by_slug
    from apps.service_accounts.exceptions import ServiceAccountNotFound

    if slug_a == slug_b:
        raise ProblemError(
            400, "Cannot compare an opp to itself", type_=TYPE_VALIDATION,
        )

    workspace = resolve_workspace_for_member(request, workspace_slug)
    ace_folder_id = access.resolve_ace_root_folder_id(workspace)
    if ace_folder_id is None:
        raise ProblemError(404, "ACE root folder not found", type_=TYPE_NOT_FOUND)

    try:
        client = CachedDriveClient(get_drive_client(workspace=workspace), bypass=False)
    except ServiceAccountNotFound as exc:
        raise ProblemError(500, "Drive not configured", detail=str(exc)) from exc

    try:
        snap_a = load_opp(client, ace_folder_id=ace_folder_id, slug=slug_a)
    except FileNotFoundError as exc:
        raise ProblemError(404, f"No opp named {slug_a!r}", type_=TYPE_NOT_FOUND) from exc
    try:
        snap_b = load_opp(client, ace_folder_id=ace_folder_id, slug=slug_b)
    except FileNotFoundError as exc:
        raise ProblemError(404, f"No opp named {slug_b!r}", type_=TYPE_NOT_FOUND) from exc

    access.overlay_workspace_display_name(snap_a.opp, slug_a, workspace=workspace)
    access.overlay_workspace_display_name(snap_b.opp, slug_b, workspace=workspace)

    score_a = score_b = None
    passed_a = passed_b = None
    try:
        card_a = load_opp_card_by_slug(client, ace_folder_id=ace_folder_id, slug=slug_a)
        score_a, passed_a = card_a.eval_score, card_a.eval_passed
    except Exception as exc:  # noqa: BLE001
        log.warning("cross_opp_compare: failed to load card for %r: %s", slug_a, exc)
    try:
        card_b = load_opp_card_by_slug(client, ace_folder_id=ace_folder_id, slug=slug_b)
        score_b, passed_b = card_b.eval_score, card_b.eval_passed
    except Exception as exc:  # noqa: BLE001
        log.warning("cross_opp_compare: failed to load card for %r: %s", slug_b, exc)

    score_delta = (
        score_b - score_a if score_a is not None and score_b is not None else None
    )

    return JsonResponse({
        "a": serialize_opp_snapshot(snap_a),
        "b": serialize_opp_snapshot(snap_b),
        "summary": {
            "score_a": score_a,
            "passed_a": passed_a,
            "score_b": score_b,
            "passed_b": passed_b,
            "score_delta": score_delta,
        },
    })
