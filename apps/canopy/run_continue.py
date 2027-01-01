"""Continue an ACE run whose canopy turn ENDED NORMALLY with phases still to run.

ace-web restarts a run in two cases, and both are about a turn that DIED:
``Session.interrupted()`` (a non-terminal turn with a stale heartbeat) and
``Session.resumable_after_deploy()`` (that, or a turn a deploy cancelled). A
canopy turn that simply finished is reconciled to ``status="complete"``, which
neither scope matches. An ``/ace:run`` is routinely longer than one turn (a
runner lease, a context budget, a turn cap), so a run whose turn ended cleanly
between phases sat there, looking "in progress", until somebody noticed and
pressed Resume. This module is the missing third case.

It only ever looks at ace-web's own records: a ``Session`` row ace-web made,
dispatched to canopy itself (``canopy_session_id``), and started with ``/ace:run``.
It never lists or searches canopy's sessions, so an ACE session someone opened in
canopy, or a run started anywhere else, is out of its reach.

It continues a run only when ALL of these hold — anything else is a stop that
belongs to a person, or a run that is simply over:

- the run's latest turn is a canopy turn that canopy says is ``done`` (not
  failed/cancelled/lost: those are errors, and a deploy-cancel is
  ``resumable_after_deploy``'s), and it finished within
  ``CONTINUE_WINDOW_SECONDS`` — an old, finished run is never revived;
- ``run_state.yaml`` has a ``pending``/``in_progress`` phase, and the next one
  is at most ``PHASE_CEILING`` (Phase 9 is the first LLO contact and is gated
  on an award a person makes);
- no phase reads as broken (``error``/``blocked``/``failed``/``halted``), and no
  phase verdict is a ``halt…`` or ``blocker…`` — ACE writes those when it stops
  on purpose or on a ``[BLOCKER]``;
- the run is not in ``review`` mode (every boundary there is a human
  checkpoint) and no ``operator_stop_after_phase`` has fired;
- the turn's final message does not report a ``[BLOCKER]``;
- the last ``MAX_NO_PROGRESS`` auto-continues did not all leave the phase map
  unchanged (a turn that keeps ending without moving the run is a defect to
  look at, not a loop to feed).

Idempotent: the continuation re-checks, under a row lock, that the turn it
judged is still the session's latest before appending the next one, so two
sweeps racing see one continue. The next turn runs as the run's OWNER, like the
post-deploy sweep: nobody chose this turn, it continues the run they started.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
from datetime import UTC, datetime, timedelta

from django.utils import timezone

log = logging.getLogger(__name__)

CONTINUE_WINDOW_SECONDS = 6 * 3600
MAX_NO_PROGRESS = 3
PHASE_CEILING = 8
CANDIDATE_LOOKBACK_SECONDS = 2 * 24 * 3600
#: How long after a session starts a fresh ``/ace:run <ws>/<opp>`` may take to
#: create its run folder and still be adopted as that session's run.
ADOPT_WINDOW_SECONDS = 30 * 60

AUTO_CONTINUE_KEY = "auto_continue"

_PENDING = frozenset({"pending", "in_progress", "in-progress", "running", ""})
_BROKEN = ("error", "blocked", "failed", "fail", "halted", "halt")
_STOP_VERDICTS = ("halt", "blocker")


def _status_of(value) -> str:
    if isinstance(value, dict):
        value = value.get("status")
    if value is None:
        return ""
    return str(value).strip().lower()


def _is_broken(status: str) -> bool:
    return any(
        status == b or status.startswith(f"{b}-") or status.startswith(f"{b} ")
        or status.startswith(f"{b}_")
        for b in _BROKEN
    )


def continuation_block(state: dict) -> str | None:
    """Why this run must NOT be continued, or None when it should be.

    Pure: reads only the parsed ``run_state.yaml``."""
    if not isinstance(state, dict) or not state:
        return "no_run_state"
    if str(state.get("mode") or "").strip().lower() == "review":
        return "review_mode"
    stop = state.get("operator_stop_after_phase")
    if isinstance(stop, dict) and str(stop.get("status") or "").strip().lower() == "fired":
        return "operator_stop_after_phase"
    phases = state.get("phases")
    if not isinstance(phases, dict) or not phases:
        return "no_phases"

    next_pending: int | None = None
    for ordinal, (name, value) in enumerate(phases.items(), start=1):
        status = _status_of(value)
        if _is_broken(status):
            return f"phase_{name}_{status}"
        verdict = ""
        if isinstance(value, dict):
            verdict = str(value.get("verdict") or "").strip().lower()
        if verdict.startswith(_STOP_VERDICTS):
            return f"phase_{name}_verdict_{verdict}"
        if status in _PENDING and next_pending is None:
            next_pending = ordinal
    if next_pending is None:
        return "no_pending_phase"
    if next_pending > PHASE_CEILING:
        return f"next_phase_{next_pending}_needs_a_person"
    return None


def fingerprint(state: dict) -> str:
    """A digest of where the run is: every phase's status and its steps'."""
    phases = state.get("phases") if isinstance(state, dict) else None
    shape: dict = {}
    if isinstance(phases, dict):
        for name, value in phases.items():
            steps = value.get("steps") if isinstance(value, dict) else None
            step_shape = (
                {k: _status_of(v) for k, v in steps.items()} if isinstance(steps, dict) else {}
            )
            shape[name] = [_status_of(value), step_shape]
    return hashlib.sha256(json.dumps(shape, sort_keys=True).encode()).hexdigest()[:16]


def read_run_state(session) -> dict:
    """The run's ``run_state.yaml`` from Drive, or {} when it cannot be read."""
    from apps.opps import access
    from apps.opps.drive_client import get_drive_client
    from apps.opps.framework_reader import _find_child_folder, _read_state

    workspace = session.workspace
    if workspace is None:
        return {}
    root = access.resolve_ace_root_folder_id(workspace)
    if not root:
        return {}
    drive = get_drive_client(workspace=workspace)
    opp = _find_child_folder(drive.list_folder(root), session.opp_slug)
    if opp is None:
        return {}
    runs = _find_child_folder(drive.list_folder(opp.id), "runs")
    if runs is None:
        return {}
    run = _find_child_folder(drive.list_folder(runs.id), session.opp_run_id)
    if run is None:
        return {}
    return _read_state(drive, drive.list_folder(run.id))


def _run_folder_names(session) -> list[str]:
    from apps.opps import access
    from apps.opps.drive_client import get_drive_client
    from apps.opps.framework_reader import FOLDER_MIME, _find_child_folder

    root = access.resolve_ace_root_folder_id(session.workspace)
    if not root:
        return []
    drive = get_drive_client(workspace=session.workspace)
    opp = _find_child_folder(drive.list_folder(root), session.opp_slug)
    runs = _find_child_folder(drive.list_folder(opp.id), "runs") if opp else None
    if runs is None:
        return []
    return [f.name for f in drive.list_folder(runs.id) if f.mime_type == FOLDER_MIME]


def _run_id_time(run_id: str) -> datetime | None:
    m = re.fullmatch(r"(\d{8})-(\d{4})(?:-\d+)?", run_id or "")
    if not m:
        return None
    return datetime.strptime(m.group(1) + m.group(2), "%Y%m%d%H%M").replace(
        tzinfo=UTC)


def _session_named_run(session, run_id: str) -> bool:
    """Whether this session's own canopy record names ``run_id``: the proof that
    the run is its run. A record that cannot be read proves nothing."""
    from apps.canopy import client, run_dispatch, transcripts
    from apps.sessions.models import Message

    turn_ids = (
        Message.objects.filter(session=session, role="assistant")
        .exclude(canopy_turn_id="").order_by("turn_index")
        .values_list("canopy_turn_id", flat=True)
    )
    person = client.act_as(run_dispatch.actor_email(session))
    needle = re.compile(rb"(?<![\d-])" + re.escape(run_id.encode()) + rb"(?![\d-])")
    return any(
        needle.search(transcripts.fetch_turn_transcript(
            person.token, tid, path=person.transcript_path(tid)))
        for tid in turn_ids
    )


def adopt_run_id(session, *, folder_names: list[str] | None = None) -> str:
    """Give a session that started a FRESH run (``/ace:run <ws>/<opp>``, so no
    run id yet — the library build's start) the run id ACE then created.

    ACE names the run folder after the minute it starts (``YYYYMMDD-HHMM``,
    UTC) and records no link back to the session. Time finds the candidate: the
    single run folder that starts within ``ADOPT_WINDOW_SECONDS`` of the
    session, that no other session claims, while no other unadopted session of
    this opp started in the same window. The session's own canopy record must
    then name that run id (``_session_named_run``), because a run started outside
    ace-web in those minutes looks the same by time. Anything else adopts nothing.
    Without this the session has no ``opp_run_id`` and can be neither resumed
    nor continued. Returns the (possibly unchanged) run id."""
    from apps.sessions.models import Session

    if session.opp_run_id or not session.opp_slug or session.workspace is None:
        return session.opp_run_id
    start = session.created_at.replace(second=0, microsecond=0)
    end = session.created_at + timedelta(seconds=ADOPT_WINDOW_SECONDS)
    siblings = Session.objects.filter(
        workspace=session.workspace, opp_slug=session.opp_slug,
    ).exclude(pk=session.pk)
    if siblings.filter(
        opp_run_id="",
        created_at__gte=session.created_at - timedelta(seconds=ADOPT_WINDOW_SECONDS),
        created_at__lte=end,
    ).exists():
        return ""
    claimed = set(siblings.exclude(opp_run_id="").values_list("opp_run_id", flat=True))
    names = _run_folder_names(session) if folder_names is None else folder_names
    fits = [
        n for n in names
        if n not in claimed and (t := _run_id_time(n)) is not None and start <= t <= end
    ]
    if len(fits) != 1:
        return ""
    if not _session_named_run(session, fits[0]):
        log.info("session %s: its canopy record does not name run %s; not adopted",
                 session.slug, fits[0])
        return ""
    if Session.objects.filter(pk=session.pk, opp_run_id="").update(opp_run_id=fits[0]):
        session.opp_run_id = fits[0]
        log.info("session %s adopted run %s", session.slug, fits[0])
    return session.opp_run_id


def _parse_ts(value) -> datetime | None:
    if not value:
        return None
    try:
        ts = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return ts if ts.tzinfo else timezone.make_aware(ts)


def _no_progress_streak(session, fp: str) -> int:
    """How many of the most recent user turns were auto-continues taken at this
    same fingerprint, counting back until the first one that was not."""
    from apps.sessions.models import Message

    streak = 0
    for msg in Message.objects.filter(session=session, role="user").order_by("-turn_index"):
        content = msg.content if isinstance(msg.content, dict) else {}
        marker = content.get(AUTO_CONTINUE_KEY)
        if not isinstance(marker, dict) or marker.get("fingerprint") != fp:
            break
        streak += 1
    return streak


def _started_as_a_run(session) -> bool:
    """Whether ace-web started this session with ``/ace:run``. Continuing sends
    that command, so a session started as anything else would become a full run."""
    from apps.sessions.models import Message

    first = Message.objects.filter(session=session, role="user").order_by("turn_index").first()
    return first is not None and (first.plaintext or "").split()[:1] == ["/ace:run"]


def _final_text_reports_blocker(message) -> bool:
    text = (message.plaintext or "")[-4000:]
    return "[BLOCKER]" in text


def continue_ended_run(session, *, now: datetime | None = None) -> dict:
    """Judge one run and, when it qualifies, append and dispatch its next turn.

    Returns ``{"slug", "opp_run_id", "action", "reason"}`` with action one of
    ``continued`` / ``skipped`` / ``failed``. Never raises for a judgement; a
    dispatch failure comes back as ``failed``."""
    from django.db import transaction

    from apps.canopy import run_dispatch, run_state
    from apps.sessions.api import resume_session_run
    from apps.sessions.models import Message, Session

    now = now or timezone.now()
    out = {"slug": session.slug, "opp_run_id": session.opp_run_id}

    def _skip(reason: str) -> dict:
        return {**out, "action": "skipped", "reason": reason}

    if not session.opp_slug:
        return _skip("not_an_opp_run")
    if not (run_dispatch.enabled() and session.canopy_session_id):
        return _skip("not_canopy_dispatched")
    if not _started_as_a_run(session):
        return _skip("not_started_as_a_run")

    ex = run_state.reconcile_session(session)
    if ex["state"] != "done":
        return _skip(f"turn_{ex['state']}")
    finished = _parse_ts(ex.get("finished_at"))
    if finished is None or now - finished > timedelta(seconds=CONTINUE_WINDOW_SECONDS):
        return _skip("turn_ended_too_long_ago")

    latest = (
        Message.objects.filter(session=session, role="assistant").order_by("-turn_index").first()
    )
    if latest is None or latest.canopy_turn_id != ex.get("canopy_turn_id"):
        return _skip("latest_turn_changed")
    if _final_text_reports_blocker(latest):
        return _skip("final_message_reports_blocker")

    # After the checks above: proving the id reads the session's whole record.
    if not session.opp_run_id:
        try:
            adopt_run_id(session)
        except Exception as exc:  # noqa: BLE001 — a Drive or canopy hiccup is a skip
            log.warning("run id adoption failed for %s: %s", session.slug, exc)
        if not session.opp_run_id:
            return _skip("run_id_unknown")
        out["opp_run_id"] = session.opp_run_id

    try:
        state = read_run_state(session)
    except Exception as exc:  # noqa: BLE001 — an unreadable run is a skip, never a guess
        log.warning("run_state read failed for %s: %s", session.slug, exc)
        return _skip("run_state_unreadable")
    block = continuation_block(state)
    if block:
        return _skip(block)
    fp = fingerprint(state)
    if _no_progress_streak(session, fp) >= MAX_NO_PROGRESS:
        return _skip("no_progress")

    with transaction.atomic():
        locked = Session.objects.select_for_update().get(pk=session.pk)
        current = (
            Message.objects.filter(session=locked, role="assistant")
            .order_by("-turn_index").first()
        )
        if current is None or current.pk != latest.pk:
            return _skip("latest_turn_changed")
        res = resume_session_run(
            locked,
            marker={"fingerprint": fp, "after_turn": ex.get("canopy_turn_id"),
                    "at": now.isoformat()},
        )
    if res is None:
        return _skip("not_an_opp_run")
    try:
        run_dispatch.start_turn(res["assistant_message_id"])  # as the run's owner
    except run_dispatch.DispatchError as exc:
        log.warning("auto-continue dispatch failed for %s: %s", session.slug, exc.detail)
        return {**out, "action": "failed", "reason": exc.detail}
    return {**out, "action": "continued", "reason": f"fingerprint {fp}"}


def candidates(workspace=None):
    """Sessions worth judging: canopy-dispatched ACE opp runs touched recently."""
    from apps.sessions.models import Session

    floor = timezone.now() - timedelta(seconds=CANDIDATE_LOOKBACK_SECONDS)
    qs = (
        Session.objects.exclude(canopy_session_id="").exclude(opp_slug="")
        .filter(messages__role="assistant", messages__created_at__gte=floor)
        .distinct()
        .order_by("-updated_at")
    )
    if workspace is not None:
        qs = qs.filter(workspace=workspace)
    return list(qs)


def continue_ended_runs(workspace=None) -> dict:
    """Judge every candidate; best-effort per run (one bad run never stops it)."""
    results = []
    for s in candidates(workspace):
        try:
            results.append(continue_ended_run(s))
        except Exception as exc:  # noqa: BLE001
            log.warning("auto-continue failed for %s: %s", s.slug, exc)
            results.append({"slug": s.slug, "opp_run_id": s.opp_run_id,
                            "action": "failed", "reason": str(exc)})
    return {
        "continued": [r for r in results if r["action"] == "continued"],
        "skipped": [r for r in results if r["action"] == "skipped"],
        "failed": [r for r in results if r["action"] == "failed"],
    }
