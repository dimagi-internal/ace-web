"""Django Ninja v2 router for the sessions surface."""
from __future__ import annotations

import datetime as dt
import logging
from typing import Annotated

from django.http import HttpRequest, HttpResponse
from ninja import Path, Router

from apps.api.auth import session_auth
from apps.api.deps import resolve_workspace_for, resolve_workspace_for_member
from apps.api.errors import (
    TYPE_CONFLICT,
    TYPE_FORBIDDEN,
    TYPE_NOT_FOUND,
    TYPE_UPSTREAM,
    TYPE_VALIDATION,
    ProblemError,
)
from apps.api.pagination import Page, paginate
from apps.workspaces import permissions as perms

from .schemas import SessionCreateIn, SessionListOut, SessionPatchIn

log = logging.getLogger(__name__)

router = Router(auth=session_auth, tags=["sessions"])


# ---------------------------------------------------------------------------
# Helpers — session ORM loading and shape mapping
# ---------------------------------------------------------------------------


def _session_to_list_dict(session, *, interrupted_ids: set | None = None) -> dict:
    """Map a Session ORM instance to a SessionListOut-compatible dict.

    Respects the ``first_user_plaintext`` and ``opp_display_name_annotated``
    annotations added by the list queryset.

    ``interrupted_ids`` lets the list path resolve ``is_interrupted`` for a
    whole page with one query instead of one per row; single-session callers
    omit it and pay for a targeted existence check.
    """
    from apps.sessions.serializers import _truncate_preview

    # preview
    annotated_preview = getattr(session, "first_user_plaintext", None)
    if annotated_preview is not None:
        preview = _truncate_preview(annotated_preview)
    else:
        msg = (
            session.messages.filter(role="user")
            .order_by("turn_index")
            .values_list("plaintext", flat=True)
            .first()
        )
        preview = _truncate_preview(msg or "")

    # opp display name
    annotated_opp = getattr(session, "opp_display_name_annotated", None)
    if annotated_opp is not None:
        opp_display_name = annotated_opp or ""
    elif session.opp_slug:
        from apps.opps.models import OppWorkspace
        opp_display_name = (
            OppWorkspace.objects.filter(
                workspace_id=session.workspace_id,
                slug=session.opp_slug,
            )
            .values_list("display_name", flat=True)
            .first()
            or ""
        )
    else:
        opp_display_name = ""

    # opp_step_skill display
    opp_step_skill_display = ""
    if session.opp_step_skill:
        try:
            from django.conf import settings as _s

            from apps.system.reader import skill_display_names
            lookup = skill_display_names(getattr(_s, "ACE_PLUGIN_PATH", "") or "")
            opp_step_skill_display = lookup.get(session.opp_step_skill, session.opp_step_skill)
        except Exception:  # noqa: BLE001
            opp_step_skill_display = session.opp_step_skill

    return {
        "slug": session.slug,
        "title": session.title,
        "status": session.status,
        "backend_kind": session.backend_kind,
        "source": session.source,
        "cli_session_id": session.cli_session_id,
        "created_at": session.created_at,
        "updated_at": session.updated_at,
        "message_count": session.messages.count(),
        "preview": preview,
        "opp_slug": session.opp_slug or "",
        "opp_run_id": session.opp_run_id or "",
        "opp_step_skill": session.opp_step_skill or "",
        "opp_display_name": opp_display_name,
        "opp_step_skill_display": opp_step_skill_display,
        "is_interrupted": _is_interrupted(session, interrupted_ids),
    }


def _is_interrupted(session, interrupted_ids: set | None) -> bool:
    """Whether this run died mid-flight (see ``Session.interrupted``).

    This is the one "why is this row interesting?" signal ace-web can compute
    from its OWN data. It is deliberately not a `halt_cause` read out of
    `run_state.yaml`: that file carries no halt-reason field (ace-web models
    a run as in_progress | complete — see `apps/opps/sync.py:150-163`), and
    mirroring Drive state into Postgres is not how this codebase reads opp
    state.
    """
    from apps.sessions.models import Session

    if interrupted_ids is not None:
        return session.pk in interrupted_ids
    return Session.interrupted().filter(pk=session.pk).exists()


def _session_to_detail_dict(session) -> dict:
    """Map a Session to a SessionOut-compatible dict (includes messages)."""
    base = _session_to_list_dict(session)
    msgs = [
        {
            "id": m.id,
            "turn_index": m.turn_index,
            "role": m.role,
            "content": m.content,
            "plaintext": m.plaintext,
            "status": m.status,
            "error_detail": m.error_detail,
            "started_at": m.started_at,
            "completed_at": m.completed_at,
            "created_at": m.created_at,
        }
        for m in session.messages.all().order_by("turn_index")
    ]
    base["messages"] = msgs
    return base


def _load_session_in_workspace(slug: str, workspace) -> object | None:
    """Load a session filtered by workspace.

    Returns None when the session doesn't exist or doesn't belong to this
    workspace. Workspace membership is already verified upstream by
    resolve_workspace_for_member.
    """
    from apps.sessions.models import Session

    return (
        Session.objects.select_related("workspace")
        .filter(slug=slug, workspace=workspace)
        .first()
    )


# ---------------------------------------------------------------------------
# 2.2.2 — GET / — list sessions (paginated, workspace-scoped)
# ---------------------------------------------------------------------------


def _parse_since(raw: str) -> dt.datetime:
    """Parse the `since` cursor value, or raise a 422 problem.

    Accepts anything `datetime.fromisoformat` takes, including a trailing
    `Z`. A naive value is interpreted in the current timezone so a caller
    that omits the offset still gets a sane window rather than a silent
    UTC-vs-local skew.
    """
    from django.utils import timezone

    try:
        parsed = dt.datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError as e:
        raise ProblemError(
            422,
            f"`since` must be an ISO 8601 datetime, got {raw!r}",
            type_=TYPE_VALIDATION,
        ) from e
    if timezone.is_naive(parsed):
        parsed = timezone.make_aware(parsed)
    return parsed


def _validate_choice(value: str, field: str, allowed: tuple[str, ...]) -> str:
    if value not in allowed:
        raise ProblemError(
            422,
            f"`{field}` must be one of {', '.join(allowed)}; got {value!r}",
            type_=TYPE_VALIDATION,
        )
    return value


def list_sessions_in_workspace(
    workspace,
    *,
    opp_slug: str | None,
    archived: bool,
    since: str | None = None,
    source: str | None = None,
    opp_run_id: str | None = None,
    status: str | None = None,
    halted: bool | None = None,
) -> list[dict]:
    """Return session dicts for this workspace, optionally filtered.

    Filters exist so a recurring reviewer can sweep the corpus server-side
    instead of pulling every session and filtering in the client
    (dimagi-internal/ace-web#706):

    * ``since``      — ISO 8601; keeps rows with ``updated_at >= since``.
      INCLUSIVE on purpose: a caller advancing a cursor to the newest
      ``updated_at`` it saw re-reads the boundary rows rather than risking
      a row that shares that timestamp being skipped. Re-reading is cheap;
      a silently missed session is not.
    * ``source``     — ``web`` | ``upload``.
    * ``opp_run_id`` — exact match, to scope a sweep to one run.
    * ``status``     — exact match. When given it REPLACES the ``archived``
      toggle, so `?status=archived` and `?archived=true` mean the same
      thing and `?status=active` isn't silently intersected.
    * ``halted``     — ``true`` keeps only runs that died mid-flight
      (``Session.interrupted``), ``false`` keeps only those that didn't.

    Ordering is ``(-updated_at, -id)``. The id tiebreaker is what makes the
    cursor stable: without it, rows sharing an ``updated_at`` can reorder
    between requests and a paging reviewer both repeats and skips rows.

    The monkeypatch target in contract tests is this module-level function.
    """
    from django.db.models import OuterRef, Subquery

    from apps.opps.models import OppWorkspace
    from apps.sessions.models import Message, Session

    qs = Session.objects.filter(workspace=workspace)
    if opp_slug:
        qs = qs.filter(opp_slug=opp_slug)
    if status is not None:
        qs = qs.filter(
            status=_validate_choice(
                status, "status", tuple(c[0] for c in Session.STATUS_CHOICES)
            )
        )
    elif archived:
        qs = qs.filter(status="archived")
    else:
        qs = qs.exclude(status="archived")
    if since is not None:
        qs = qs.filter(updated_at__gte=_parse_since(since))
    if source is not None:
        qs = qs.filter(
            source=_validate_choice(
                source, "source", tuple(c[0] for c in Session.SOURCE_CHOICES)
            )
        )
    if opp_run_id:
        qs = qs.filter(opp_run_id=opp_run_id)
    if halted is not None:
        halted_pks = Session.interrupted().values("pk")
        qs = qs.filter(pk__in=halted_pks) if halted else qs.exclude(pk__in=halted_pks)

    first_user_msg = (
        Message.objects.filter(session=OuterRef("pk"), role="user")
        .order_by("turn_index")
        .values("plaintext")[:1]
    )
    matching_opp = (
        OppWorkspace.objects.filter(
            workspace_id=OuterRef("workspace_id"),
            slug=OuterRef("opp_slug"),
        )
        .values("display_name")[:1]
    )
    qs = qs.annotate(
        first_user_plaintext=Subquery(first_user_msg),
        opp_display_name_annotated=Subquery(matching_opp),
    ).order_by("-updated_at", "-id")

    rows = list(qs)
    # One query for the whole page instead of one per row.
    interrupted_ids = set(
        Session.interrupted()
        .filter(pk__in=[s.pk for s in rows])
        .values_list("pk", flat=True)
    )
    return [_session_to_list_dict(s, interrupted_ids=interrupted_ids) for s in rows]


@router.get(
    "",
    response=Page[SessionListOut],
    summary="List sessions in workspace",
    openapi_extra={"x-mcp-expose": True},
)
def list_sessions(
    request: HttpRequest,
    workspace_slug: Annotated[str, Path()],
    offset: int = 0,
    limit: int = 50,
    opp_slug: str | None = None,
    archived: bool = False,
    since: str | None = None,
    source: str | None = None,
    opp_run_id: str | None = None,
    status: str | None = None,
    halted: bool | None = None,
) -> Page[SessionListOut]:
    """List sessions, newest-updated first.

    `since` / `source` / `opp_run_id` / `status` / `halted` let a recurring
    reviewer sweep only what changed instead of pulling the whole corpus —
    see `list_sessions_in_workspace` for the exact semantics of each, and
    for why `since` is inclusive and the ordering carries an id tiebreaker.
    """
    workspace = resolve_workspace_for_member(request, workspace_slug)
    sessions = list_sessions_in_workspace(
        workspace,
        opp_slug=opp_slug,
        archived=archived,
        since=since,
        source=source,
        opp_run_id=opp_run_id,
        status=status,
        halted=halted,
    )
    return paginate(
        [SessionListOut.model_validate(s) for s in sessions],
        offset=offset,
        limit=limit,
    )


# ---------------------------------------------------------------------------
# Interrupted runs — resume candidates (deterministic deploy-kill detection)
# Registered BEFORE /{slug} so the literal path isn't matched as a slug.
# ---------------------------------------------------------------------------


def interrupted_runs_in_workspace(workspace) -> list[dict]:
    """Runs killed mid-flight (e.g. ECS task replaced by a deploy): a
    non-terminal assistant turn with a stale/absent driver heartbeat. The
    monkeypatch target in contract tests is this module-level function."""
    from apps.sessions.models import Session

    out = []
    for s in Session.interrupted().filter(workspace=workspace).order_by("-updated_at"):
        out.append({
            "slug": s.slug,
            "opp_slug": s.opp_slug or None,
            "opp_run_id": s.opp_run_id or None,
            "title": s.title,
            "driver_heartbeat_at": (
                s.driver_heartbeat_at.isoformat() if s.driver_heartbeat_at else None
            ),
            "updated_at": s.updated_at.isoformat() if s.updated_at else None,
        })
    return out


@router.get("/interrupted", summary="Runs interrupted mid-flight (resume candidates)")
def interrupted_runs(
    request: HttpRequest,
    workspace_slug: Annotated[str, Path()],
) -> HttpResponse:
    from django.http import JsonResponse

    workspace = resolve_workspace_for_member(request, workspace_slug)
    return JsonResponse({"items": interrupted_runs_in_workspace(workspace)})


def _run_skips_evals(session) -> bool:
    """Whether the run this session drives was started without evals.

    A resume continues the SAME run, so it keeps the run's eval setting. The
    first ``/ace:run`` turn says it: a seeded run starts with ``--no-evals``,
    a library build (``apps/opps/library_run.py``) without. Before this, every
    resume appended ``--no-evals``, so one resume silently turned evals off for
    the rest of a run that had them on (trickleup-povgrad/20261214-1730: Phase
    3 closed ``partial-evals-skipped``). No ``/ace:run`` turn on record keeps
    the old default, ``--no-evals``."""
    from apps.sessions.models import Message

    first = (
        Message.objects.filter(session=session, role="user", plaintext__startswith="/ace:run")
        .order_by("turn_index")
        .first()
    )
    if first is None:
        return True
    return "--no-evals" in first.plaintext.split()


def resume_session_run(session, *, sender=None, marker: dict | None = None) -> dict | None:
    """Re-launch an interrupted ACE opp run on its EXISTING session + run_id by
    appending a fresh ``/ace:run <slug>/<run_id>`` resume turn (the orchestrator
    picks up from run_state.yaml where it died). Returns
    {assistant_message_id, command, slug} or None if the session isn't a
    resumable ACE opp run (ad-hoc chats have no run_state to resume from).

    ``sender`` is the person who asked for the resume; the appended user turn
    records them. ``None`` — the post-deploy sweep, which nobody clicked —
    records the run's owner, whose run it is continuing.

    ``marker`` — set by the auto-continue (``apps.canopy.run_continue``) — is
    stored on the appended user turn under ``content["auto_continue"]``; it is
    how the next judgement counts continues that made no progress.

    The caller spawns the driver for assistant_message_id. Monkeypatch target
    in contract tests."""
    from django.db import models, transaction
    from django.utils import timezone

    from apps.sessions.models import Message

    if not session.opp_run_id or not session.opp_slug:
        return None  # ACE opp runs only
    # Workspace-qualified when the session has one: a bare `<opp>/<run>` makes
    # ACE resolve the .env default workspace, which on a shared runner need not
    # be the one this run lives in.
    ws_slug = getattr(session.workspace, "slug", "") if session.workspace_id else ""
    path = f"{session.opp_slug}/{session.opp_run_id}"
    command = f"/ace:run {ws_slug + '/' if ws_slug else ''}{path}"
    if _run_skips_evals(session):
        command += " --no-evals"
    with transaction.atomic():
        # Retire the dead turn so the resume scope stops flagging it — BOTH kill
        # modes: a hard-killed turn left streaming/pending, AND a gracefully
        # cancelled turn already marked error:'cancelled (partial:...)'. Rewriting
        # the detail off the 'cancelled' prefix is what stops resumable_after_deploy
        # re-matching it on the next sweep (no double-resume).
        Message.objects.filter(
            models.Q(status__in=("streaming", "pending"))
            | models.Q(status="error", error_detail__startswith="cancelled"),
            session=session,
            role="assistant",
        ).update(
            status="error",
            error_detail="superseded by auto-resume",
            completed_at=timezone.now(),
        )
        next_idx = (
            Message.objects.filter(session=session).aggregate(m=models.Max("turn_index"))["m"] or 0
        ) + 1
        Message.objects.create(
            session=session, turn_index=next_idx, role="user",
            sender_user=sender if sender is not None else session.owner,
            content=(
                {"text": command, "auto_continue": marker} if marker else {"text": command}
            ),
            plaintext=command, status="complete",
            completed_at=timezone.now(),
        )
        assistant_msg = Message.objects.create(
            session=session, turn_index=next_idx + 1, role="assistant",
            content={"text": ""}, plaintext="", status="pending",
        )
        # Stamp the beacon fresh NOW (before the driver's first heartbeat ~30s
        # out) so a concurrent detector / second post-deploy hook can't see the
        # just-created pending turn as interrupted and double-resume it.
        from apps.sessions.models import Session as _S
        _S.objects.filter(pk=session.pk).update(driver_heartbeat_at=timezone.now())
    return {"assistant_message_id": assistant_msg.id, "command": command, "slug": session.slug}


def may_run_resume_sweep(user, workspace) -> bool:
    """Who may trigger the post-deploy sweep — the SYSTEM caller, not any member.

    The sweep dispatches every interrupted run as that run's OWNER (it continues
    what a deploy killed; nobody chose those runs). Gated only on membership, it
    let any member — partner workspaces hold external reviewers as members —
    make every interrupted run in the workspace execute with its owner's
    authority. So the caller must be one of:

    - a workspace OWNER. The deploy PAT (secret ``ACE_WEB_DEPLOY_PAT``) is a
      personal token; its user is not recorded anywhere in this repo, but the
      only identities that mint it (a human via ``/ace:ace-web-pat-mint``, or
      ACE's own login) are owners of the workspace it sweeps;
    - ``is_staff`` (a site operator);
    - an email named in ``settings.ACE_RESUME_SWEEP_CALLERS`` — the explicit
      deploy identity, for a deployment whose sweep token is not an owner.
    """
    from django.conf import settings

    from apps.workspaces import permissions as perms

    if getattr(user, "is_staff", False):
        return True
    email = (getattr(user, "email", "") or "").strip().lower()
    if email and email in {e.strip().lower() for e in settings.ACE_RESUME_SWEEP_CALLERS}:
        return True
    return perms.can(user, workspace, perms.OWN)


@router.post(
    "/resume-interrupted",
    summary="Resume all interrupted ACE opp runs (post-deploy self-heal)",
)
def resume_interrupted(
    request: HttpRequest,
    workspace_slug: Annotated[str, Path()],
) -> HttpResponse:
    """Bulk-resume every interrupted ACE opp run in the workspace. Intended for
    the post-deploy hook: after a rollout drains the tasks driving live runs,
    this relaunches them from run_state.yaml. Single serial call → no
    double-spawn race.

    SYSTEM-initiated, so each run continues AS ITS OWNER — deliberately unlike
    ``resume_run``. Nobody chose these runs: the sweep restarts what a deploy
    killed, inside ``resumable_after_deploy``'s 30-min window, with the fixed
    resume command, so the authority is the owner's who started the run. The
    caller (the deploy PAT) is not the person the run is for, and acting as it
    would re-attribute every run in the workspace to the deploy identity.

    Best-effort per session, never all-or-nothing: a session that cannot be
    restarted is reported in ``failed`` and the sweep carries on. Anything that
    raises here is a *self-heal* failing, and aborting the whole sweep on the
    first one leaves every later run unresumed AND unreported.

    Because it borrows each owner's authority, only the system caller may
    trigger it (``may_run_resume_sweep``: a workspace owner, staff, or a
    configured deploy identity). Any other member gets 403
    ``resume_sweep_forbidden`` and nothing is touched; a member who wants one
    run back uses ``POST /{slug}/resume``, which runs as them."""
    from django.http import JsonResponse

    from apps.canopy import run_dispatch
    from apps.sessions.models import Session

    workspace = resolve_workspace_for_member(request, workspace_slug)
    if not may_run_resume_sweep(request.user, workspace):
        raise ProblemError(
            403,
            "Only the deploy sweep may resume every run",
            type_=TYPE_FORBIDDEN,
            detail=(
                "This sweep continues every interrupted run as its owner, so it is "
                "limited to workspace owners, staff and the configured deploy "
                "identity (ACE_RESUME_SWEEP_CALLERS). To restart one run as "
                "yourself, use POST /sessions/{slug}/resume."
            ),
            extras={"code": "resume_sweep_forbidden"},
        )
    resumed: list[dict] = []
    failed: list[dict] = []
    skipped: list[dict] = []
    # ACE opp runs only (have an opp_run_id → resumable from run_state.yaml).
    # resumable_after_deploy (NOT interrupted) so the sweep catches the common
    # graceful-SIGTERM kill mode (turn marked error:'cancelled (partial:...)'),
    # not just hard kills — and is age-bounded so ancient corpses aren't revived.
    # Materialised up front: the canopy reconcile below writes the very rows the
    # queryset selects on.
    candidates = list(
        Session.resumable_after_deploy().filter(workspace=workspace).exclude(opp_run_id="")
    )
    for s in candidates:
        state = _canopy_state_for_sweep(s)
        if state is not None:
            # canopy still owns this run — it is queued (however hopelessly),
            # executing, or we could not reach canopy to find out. Resuming any
            # of those double-executes it. This is what stops the sweep from
            # re-dispatching, on every deploy forever, the very runs it
            # dispatched: a dispatched turn sits `pending` behind a beat that
            # goes stale in 90s, which is precisely resumable_after_deploy's
            # hard_kill shape. Reconciling refreshes that beat as a side effect.
            skipped.append({"slug": s.slug, "opp_run_id": s.opp_run_id, "state": state})
            continue
        res = resume_session_run(s)  # no sender: the sweep, not a person
        if res is None:
            continue
        try:
            # No actor: the turn runs as the run's owner (see docstring).
            run_dispatch.start_turn(res["assistant_message_id"])
        except run_dispatch.DispatchError as exc:
            log.warning("resume dispatch failed for %s: %s", s.slug, exc.detail)
            failed.append({"slug": s.slug, "opp_run_id": s.opp_run_id, "error": exc.detail})
            continue
        resumed.append({"slug": s.slug, "opp_run_id": s.opp_run_id})
    return JsonResponse(
        {"resumed": resumed, "count": len(resumed), "failed": failed, "skipped": skipped},
    )


@router.post(
    "/continue-ended",
    summary="Continue ACE runs whose turn ended normally with phases left",
)
def continue_ended(
    request: HttpRequest,
    workspace_slug: Annotated[str, Path()],
) -> HttpResponse:
    """The third restart case, beside ``resume-interrupted``'s two: a run whose
    canopy turn ENDED NORMALLY while phases were still pending. Neither
    ``Session.interrupted()`` nor ``resumable_after_deploy()`` matches a turn
    reconciled to ``complete``, so before this a multi-turn ``/ace:run`` stalled
    silently at every clean turn boundary.

    Judged per run by ``apps.canopy.run_continue.continue_ended_run``: never
    past a broken/blocked phase, a ``halt``/``blocker`` verdict, ``review`` mode,
    a fired operator stop, a ``[BLOCKER]`` in the final message or Phase 9; never
    a turn that ended more than ``CONTINUE_WINDOW_SECONDS`` ago; never more than
    ``MAX_NO_PROGRESS`` times without the run moving. Called on a schedule
    (``.github/workflows/continue-ended-runs.yml``) and after each deploy.

    Same authority as ``resume-interrupted`` — each run continues as its owner —
    so the same caller gate (``may_run_resume_sweep``)."""
    from django.http import JsonResponse

    from apps.canopy import run_continue
    from apps.opps import drive_health

    workspace = resolve_workspace_for_member(request, workspace_slug)
    if not may_run_resume_sweep(request.user, workspace):
        raise ProblemError(
            403,
            "Only the system sweep may continue every run",
            type_=TYPE_FORBIDDEN,
            detail=(
                "This sweep continues runs as their owners, so it is limited to "
                "workspace owners, staff and the configured deploy identity "
                "(ACE_RESUME_SWEEP_CALLERS). To continue one run as yourself, use "
                "POST /sessions/{slug}/resume."
            ),
            extras={"code": "resume_sweep_forbidden"},
        )
    out = run_continue.continue_ended_runs(workspace)
    # The one call that arrives every ten minutes whether or not anyone is
    # looking, so it is also where a Drive outage gets recorded.
    drive_health.probe(workspace)
    return JsonResponse({**out, "count": len(out["continued"])})


def _canopy_state_for_sweep(session) -> str | None:
    """The canopy execution state of a run the sweep is about to resume, or
    None when the sweep should go ahead and resume it.

    Returns a state ONLY when canopy still owns the run. A canopy turn that
    failed/was lost/was missed is exactly what the self-heal exists for, so
    those return None and the resume proceeds.

    Inert unless run execution is on: with the flag off nothing ever writes a
    ``canopy_session_id``, so gating on ``enabled()`` makes "flag off ⇒ the
    sweep behaves exactly as it did before" structural rather than incidental.
    """
    from apps.canopy import run_dispatch, run_state

    if not (run_dispatch.enabled() and session.canopy_session_id):
        return None
    try:
        state = run_state.reconcile_session(session)["state"]
    except Exception as exc:  # noqa: BLE001 — reconcile must never abort the sweep
        log.warning("canopy reconcile failed for %s: %s", session.slug, exc)
        return run_state.UNKNOWN
    if run_state.is_alive(state) or state == run_state.UNKNOWN:
        return state
    return None


@router.post("/{slug}/resume", summary="Resume one interrupted run")
def resume_run(
    request: HttpRequest,
    workspace_slug: Annotated[str, Path()],
    slug: Annotated[str, Path()],
) -> HttpResponse:
    """Resume one run AS THE PERSON WHO CLICKED, never as its owner.

    Any workspace member may resume any run here, so running the turn as the
    owner let a member execute with the owner's authority — and, since
    canopy-web#1044 resolves ACE's own login to the agent, with ACE's full
    authority on an ace@-owned run. Partner workspaces hold external reviewers
    as members, so that reached outsiders. Now canopy applies the clicker's
    own authority: a member gets a member's access; someone canopy knows only
    as a contact is refused here (409) before anything is written — the same
    preflight a seeded run gets (ace-web#845).
    """
    from django.http import JsonResponse

    from apps.canopy import run_dispatch

    workspace = resolve_workspace_for(request, workspace_slug, perms.CONTENT_WRITE)
    session = _load_session_in_workspace(slug, workspace)
    if session is None:
        raise ProblemError(404, "Session not found", type_=TYPE_NOT_FOUND)
    if session.opp_slug and not session.opp_run_id:
        # A fresh run (the library build's start) gets its id from ACE later.
        from apps.canopy.run_continue import adopt_run_id

        try:
            adopt_run_id(session)
        except Exception as exc:  # noqa: BLE001 — falls through to the 422 below
            log.warning("run id adoption failed for %s: %s", session.slug, exc)
    if not (session.opp_run_id and session.opp_slug):
        raise ProblemError(
            422, "Not a resumable ACE opp run (no opp_run_id)", type_=TYPE_VALIDATION,
        )
    clicker = request.user
    # BEFORE resume_session_run: a refused resume must not append a turn or
    # retire the dead one.
    try:
        run_dispatch.preflight_run_actor((getattr(clicker, "email", "") or "").strip())
    except run_dispatch.RunActorUnresolvable as exc:
        raise ProblemError(
            409,
            "You cannot execute runs in canopy",
            type_=TYPE_CONFLICT,
            detail=str(exc),
            extras={"code": "run_actor_unresolvable", "email": exc.email},
        ) from exc
    except run_dispatch.RunActorUnverified as exc:
        raise ProblemError(
            502,
            "Could not verify you in canopy",
            type_=TYPE_UPSTREAM,
            detail=str(exc),
            extras={"code": "run_actor_unverified", "email": exc.email},
        ) from exc
    res = resume_session_run(session, sender=clicker)
    if res is None:
        raise ProblemError(
            422, "Not a resumable ACE opp run (no opp_run_id)", type_=TYPE_VALIDATION,
        )
    try:
        run_dispatch.start_turn(res["assistant_message_id"], actor=clicker)
    except run_dispatch.DispatchError as exc:
        # The turn is already marked errored by the dispatcher. Say so in
        # problem+json rather than as a bare 500 with no machine-readable cause.
        raise ProblemError(
            502, "Could not start the run on canopy", type_=TYPE_UPSTREAM, detail=exc.detail,
        ) from exc
    return JsonResponse(res, status=202)


@router.get("/{slug}/execution", summary="Where this run's execution actually stands")
def session_execution(
    request: HttpRequest,
    workspace_slug: Annotated[str, Path()],
    slug: Annotated[str, Path()],
) -> HttpResponse:
    """The run's canopy execution state — including the two states that say, in
    plain words, that nothing can run it: `no_runner_configured` and
    `waiting_for_runner`. Reconciles on read (ace-web has no worker; this is the
    same compute-on-read shape `/structure` uses).

    The monkeypatch target in contract tests is
    `apps.canopy.run_state.reconcile_session`.
    """
    from django.http import JsonResponse

    from apps.canopy import run_state

    workspace = resolve_workspace_for_member(request, workspace_slug)
    session = _load_session_in_workspace(slug, workspace)
    if session is None:
        raise ProblemError(404, "Session not found", type_=TYPE_NOT_FOUND)
    return JsonResponse(run_state.reconcile_session(session))


# ---------------------------------------------------------------------------
# 2.2.3 — POST / — create session
# ---------------------------------------------------------------------------


def create_session_in_workspace(workspace, user, body: SessionCreateIn) -> dict:
    """Create a session in the given workspace and return a SessionListOut dict.

    The monkeypatch target in contract tests is this module-level function.
    """
    from apps.sessions.models import Session

    session = Session.create_with_owner(
        owner=user,
        title=body.title,
        workspace=workspace,
    )
    return _session_to_list_dict(session)


@router.post("", summary="Create session")
def create_session(
    request: HttpRequest,
    workspace_slug: Annotated[str, Path()],
    body: SessionCreateIn,
) -> HttpResponse:
    from django.http import JsonResponse

    workspace = resolve_workspace_for(request, workspace_slug, perms.CONTENT_WRITE)
    session = create_session_in_workspace(workspace, request.user, body)
    payload = SessionListOut.model_validate(session).model_dump(mode="json")
    return JsonResponse(payload, status=201)


# ---------------------------------------------------------------------------
# 2.2.4 — GET /{slug} — session detail
# ---------------------------------------------------------------------------


def get_session_detail(workspace, slug: str) -> dict | None:
    """Return a SessionOut-compatible dict or None if not found.

    The monkeypatch target in contract tests is this module-level function.
    """
    session = _load_session_in_workspace(slug, workspace)
    if session is None:
        return None
    return _session_to_detail_dict(session)


@router.get(
    "/{slug}",
    summary="Session detail",
    openapi_extra={"x-mcp-expose": True},
)
def get_session(
    request: HttpRequest,
    workspace_slug: Annotated[str, Path()],
    slug: Annotated[str, Path()],
) -> HttpResponse:
    from django.http import JsonResponse

    from .schemas import SessionOut

    workspace = resolve_workspace_for_member(request, workspace_slug)
    detail = get_session_detail(workspace, slug)
    if detail is None:
        raise ProblemError(404, "Session not found", type_=TYPE_NOT_FOUND)
    payload = SessionOut.model_validate(detail).model_dump(mode="json")
    return JsonResponse(payload)


# ---------------------------------------------------------------------------
# 2.2.5 — PATCH /{slug} — update session (title, status)
# ---------------------------------------------------------------------------


def patch_session_in_workspace(workspace, slug: str, updates: dict) -> dict | None:
    """Apply allowed field updates to a session. Returns updated dict or None.

    Only ``title`` and ``status`` may be mutated.
    The monkeypatch target in contract tests is this module-level function.
    """
    session = _load_session_in_workspace(slug, workspace)
    if session is None:
        return None
    for k, v in updates.items():
        setattr(session, k, v)
    if updates:
        session.save(update_fields=list(updates.keys()) + ["updated_at"])
    return _session_to_list_dict(session)


@router.patch("/{slug}", summary="Update session")
def update_session(
    request: HttpRequest,
    workspace_slug: Annotated[str, Path()],
    slug: Annotated[str, Path()],
    body: SessionPatchIn,
) -> HttpResponse:
    from django.http import JsonResponse

    workspace = resolve_workspace_for(request, workspace_slug, perms.CONTENT_WRITE)
    updates = body.model_dump(exclude_unset=True)
    if "status" in updates and updates["status"] not in {"active", "archived"}:
        raise ProblemError(400, "Invalid status value", type_=TYPE_VALIDATION)
    result = patch_session_in_workspace(workspace, slug, updates)
    if result is None:
        raise ProblemError(404, "Session not found", type_=TYPE_NOT_FOUND)
    payload = SessionListOut.model_validate(result).model_dump(mode="json")
    return JsonResponse(payload)


# ---------------------------------------------------------------------------
# 2.2.6 — DELETE /{slug} — delete session
# ---------------------------------------------------------------------------


def delete_session_in_workspace(workspace, slug: str) -> bool:
    """Delete session; returns True if found+deleted, False if not found.

    The monkeypatch target in contract tests is this module-level function.
    """
    from apps.sessions.models import Session

    qs = Session.objects.filter(slug=slug, workspace=workspace)
    count, _ = qs.delete()
    return count > 0


@router.delete("/{slug}", summary="Delete session")
def delete_session(
    request: HttpRequest,
    workspace_slug: Annotated[str, Path()],
    slug: Annotated[str, Path()],
) -> HttpResponse:
    workspace = resolve_workspace_for(request, workspace_slug, perms.CONTENT_WRITE)
    deleted = delete_session_in_workspace(workspace, slug)
    if not deleted:
        raise ProblemError(404, "Session not found", type_=TYPE_NOT_FOUND)
    return HttpResponse(status=204)


# ---------------------------------------------------------------------------
# 2.2.7 — GET /{slug}/messages — message history (paginated)
# ---------------------------------------------------------------------------


def list_messages_for_session(workspace, slug: str) -> list[dict] | None:
    """Return message dicts or None if the session doesn't exist.

    The monkeypatch target in contract tests is this module-level function.
    """
    session = _load_session_in_workspace(slug, workspace)
    if session is None:
        return None
    return [
        {
            "id": m.id,
            "turn_index": m.turn_index,
            "role": m.role,
            "content": m.content,
            "plaintext": m.plaintext,
            "status": m.status,
            "error_detail": m.error_detail,
            "started_at": m.started_at,
            "completed_at": m.completed_at,
            "created_at": m.created_at,
        }
        for m in session.messages.all().order_by("turn_index")
    ]


@router.get("/{slug}/messages", summary="Message history")
def list_messages(
    request: HttpRequest,
    workspace_slug: Annotated[str, Path()],
    slug: Annotated[str, Path()],
    offset: int = 0,
    limit: int = 200,
) -> HttpResponse:
    from django.http import JsonResponse

    from .schemas import MessageOut

    workspace = resolve_workspace_for_member(request, workspace_slug)
    messages = list_messages_for_session(workspace, slug)
    if messages is None:
        raise ProblemError(404, "Session not found", type_=TYPE_NOT_FOUND)
    page = paginate(
        [MessageOut.model_validate(m) for m in messages],
        offset=offset,
        limit=limit,
    )
    return JsonResponse(page.model_dump(mode="json"))


# ---------------------------------------------------------------------------
# 2.2.8 — GET /{slug}/participants — participant list
# ---------------------------------------------------------------------------


def list_participants_for_session(workspace, slug: str) -> list[dict] | None:
    """Return participant dicts or None if the session doesn't exist.

    The monkeypatch target in contract tests is this module-level function.
    """
    session = _load_session_in_workspace(slug, workspace)
    if session is None:
        return None
    return [
        {
            "user_id": p.user_id,
            "email": p.user.email,
            "display_name": p.user.display_name,
            "role": p.role,
            "joined_at": p.joined_at,
            "last_seen_at": p.last_seen_at,
        }
        for p in session.participants.select_related("user").all()
    ]


@router.get("/{slug}/participants", summary="Participant list")
def list_participants(
    request: HttpRequest,
    workspace_slug: Annotated[str, Path()],
    slug: Annotated[str, Path()],
) -> HttpResponse:
    from django.http import JsonResponse

    from .schemas import ParticipantOut

    workspace = resolve_workspace_for_member(request, workspace_slug)
    participants = list_participants_for_session(workspace, slug)
    if participants is None:
        raise ProblemError(404, "Session not found", type_=TYPE_NOT_FOUND)
    payload = [ParticipantOut.model_validate(p).model_dump(mode="json") for p in participants]
    return JsonResponse(payload, safe=False)


# ---------------------------------------------------------------------------
# 2.2.10 — GET /{slug}/cost — cost breakdown rollup
# ---------------------------------------------------------------------------


def get_cost_breakdown(workspace, slug: str) -> dict | None:
    """Return cost breakdown dict or None if not found.

    The monkeypatch target in contract tests is this module-level function.
    """
    from apps.sessions.models import Session

    session = Session.objects.filter(slug=slug, workspace=workspace).first()
    if session is None:
        return None
    breakdown = session.cost_breakdown or {}
    if not breakdown:
        return {"schema_version": 0, "totals": None, "phases": []}
    return breakdown


@router.get("/{slug}/cost", summary="Cost breakdown")
def session_cost(
    request: HttpRequest,
    workspace_slug: Annotated[str, Path()],
    slug: Annotated[str, Path()],
) -> HttpResponse:
    from django.http import JsonResponse

    from .schemas import CostBreakdownOut

    workspace = resolve_workspace_for_member(request, workspace_slug)
    breakdown = get_cost_breakdown(workspace, slug)
    if breakdown is None:
        raise ProblemError(404, "Session not found", type_=TYPE_NOT_FOUND)
    payload = CostBreakdownOut.model_validate(breakdown).model_dump(mode="json")
    return JsonResponse(payload)


# ---------------------------------------------------------------------------
# 2.2.11 — GET /{slug}/structure — recursive structure tree
# ---------------------------------------------------------------------------


def get_structure_tree(
    workspace, slug: str, if_none_match: str | None = None
) -> tuple[dict | None, str | None, bool]:
    """Return (tree_dict, etag, not_modified) for a session.

    Returns (None, None, False) if the session doesn't exist.
    Returns (empty_dict, None, False) if no raw JSONL is available.
    Returns ({}, etag, True) on 304 hit.
    Returns (tree, etag, False) on cache miss.

    The monkeypatch target in contract tests is this module-level function.
    """
    import hashlib as _hashlib
    import logging as _logging

    from apps.ingest.parser import parse_session_bytes
    from apps.ingest.sources import read_session_transcript
    from apps.ingest.structure_aggregator import SCHEMA_VERSION, aggregate
    from apps.sessions.models import Session

    _log = _logging.getLogger(__name__)

    session = Session.objects.filter(slug=slug, workspace=workspace).first()
    if session is None:
        return None, None, False

    # Where these bytes live is the SESSION's property, not this view's — see
    # apps/ingest/sources.py. For a canopy-executed run this seats the cache
    # row from canopy's per-turn transcripts if the turn set has moved.
    read = read_session_transcript(session)
    raw = read.raw
    if not raw:
        # The seam says WHY, so an unreadable blob still reads "parse-failed"
        # (as it did when the gunzip sat inside this function's try) and an
        # unreachable canopy is not reported as "nothing was ever recorded".
        return (
            {
                "schema_version": 0,
                "session": None,
                "phases": [],
                "unavailable_reason": read.reason or "no-raw-jsonl",
            },
            None,
            False,
        )

    # The ETag is the hash of the bytes we are ABOUT TO SERVE, not of a row we
    # looked up separately. It used to be `IngestUpload.content_sha256`, which
    # for every pre-existing row is the same number — but a session can now
    # have two rows, and the seam can serve the local prefix when the canopy
    # cache is unreachable, so "the newest row's hash" is no longer guaranteed
    # to describe what went out.
    etag = f'"v{SCHEMA_VERSION}:{_hashlib.sha256(raw).hexdigest()}"'
    if etag and if_none_match == etag:
        return {}, etag, True

    try:
        _parsed, events = parse_session_bytes(raw)
        tree = aggregate(events)
    except Exception:
        _log.exception("structure aggregation failed for session %s", slug)
        return (
            {
                "schema_version": 0,
                "session": None,
                "phases": [],
                "unavailable_reason": "parse-failed",
            },
            None,
            False,
        )

    return tree, etag, False


@router.get("/{slug}/structure", summary="Session structure tree")
def session_structure(
    request: HttpRequest,
    workspace_slug: Annotated[str, Path()],
    slug: Annotated[str, Path()],
) -> HttpResponse:
    from django.http import JsonResponse

    workspace = resolve_workspace_for_member(request, workspace_slug)
    if_none_match = request.headers.get("If-None-Match")
    tree, etag, not_modified = get_structure_tree(workspace, slug, if_none_match=if_none_match)
    if tree is None:
        raise ProblemError(404, "Session not found", type_=TYPE_NOT_FOUND)
    if not_modified:
        return HttpResponse(status=304)
    response = JsonResponse(tree)
    if etag:
        response["ETag"] = etag
    return response


