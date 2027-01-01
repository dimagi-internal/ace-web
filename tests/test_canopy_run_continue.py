"""apps.canopy.run_continue — a run whose turn ENDED NORMALLY with phases left
gets its next turn; a run stopped for a person never does."""

from datetime import UTC, timedelta
from unittest import mock

import pytest
from django.contrib.auth import get_user_model
from django.test import override_settings
from django.utils import timezone

from apps.canopy import run_continue
from apps.sessions.models import Message, Session

User = get_user_model()
pytestmark = pytest.mark.django_db

ON = dict(
    CANOPY_BASE_URL="http://canopy.test", CANOPY_SIGNING_KEY="test-key",
    CANOPY_WORKSPACE="connect", CANOPY_AGENT_SLUG="ace", CANOPY_RUN_EXECUTION=True,
)

_SEQ = iter(range(1, 10_000))

MID_RUN = {
    "mode": "auto",
    "phases": {
        "idea-to-design": {"status": "done", "verdict": "pass"},
        "scenarios-and-acceptance": {"status": "done"},
        "commcare-setup": {"status": "in_progress", "steps": {"pdd-to-deliver-app": "in_progress"}},
        "connect-setup": {"status": "pending"},
        "ocs-setup": {"status": "pending"},
        "qa-and-training": {"status": "pending"},
        "synthetic-data-and-workflows": {"status": "pending"},
        "solicitation-management": {"status": "pending"},
        "execution-management": {"status": "pending"},
        "closeout": {"status": "pending"},
    },
}


def _with(state, **phase_overrides):
    import copy

    s = copy.deepcopy(state)
    for name, value in phase_overrides.items():
        s["phases"][name] = value
    return s


def _run(turn_id="turn-1", text="Phase 3 chunk 3 done.", command="/ace:run x --no-evals"):
    user = User.objects.create_user(email=f"o{next(_SEQ)}@dimagi.com")
    s = Session.create_with_owner(
        owner=user, title="t", opp_slug="trickleup-povgrad", opp_run_id="20261214-1730",
        canopy_session_id="sess-1",
    )
    Message.objects.create(
        session=s, turn_index=1, role="user", content={"text": command}, plaintext=command,
        status="complete",
    )
    Message.objects.create(
        session=s, turn_index=2, role="assistant", content={"text": text}, plaintext=text,
        status="streaming", canopy_turn_id=turn_id,
    )
    return s


def _canopy(status="done", finished_ago=60):
    finished = (
        (timezone.now() - timedelta(seconds=finished_ago)).isoformat()
        if finished_ago is not None else None
    )
    return (
        mock.patch("apps.canopy.client.visitor_token",
                   return_value={"token": "t", "kind": "user"}),
        mock.patch("apps.canopy.client.Principal.get_turn",
                   return_value={"status": status, "finished_at": finished}),
        mock.patch("apps.canopy.client.Principal.list_unclaimable", return_value=[]),
        mock.patch("apps.canopy.run_state._recompute_cost"),
    )


def _judge(session, state, *, status="done", finished_ago=60):
    dispatched = []
    a, b, c, d = _canopy(status, finished_ago)
    with a, b, c, d, \
            mock.patch.object(run_continue, "read_run_state", return_value=state), \
            mock.patch("apps.canopy.run_dispatch.start_turn",
                       side_effect=lambda mid, actor=None: dispatched.append((mid, actor))):
        res = run_continue.continue_ended_run(session)
    return res, dispatched


# --- the pure judgement ----------------------------------------------------


def test_mid_run_with_pending_phases_continues():
    assert run_continue.continuation_block(MID_RUN) is None


@pytest.mark.parametrize("status", ["error", "blocked", "failed", "halted", "blocked-on-stale-mcp"])
def test_a_broken_phase_is_a_stop(status):
    state = _with(MID_RUN, **{"commcare-setup": {"status": status}})
    assert run_continue.continuation_block(state).startswith("phase_commcare-setup_")


@pytest.mark.parametrize("verdict", ["halt-at-phase-8-to-9-boundary", "blocker-retry-cap"])
def test_a_halt_or_blocker_verdict_is_a_stop(verdict):
    state = _with(MID_RUN, **{"scenarios-and-acceptance": {"status": "done", "verdict": verdict}})
    assert "verdict" in run_continue.continuation_block(state)


def test_review_mode_is_a_human_checkpoint():
    assert run_continue.continuation_block({**MID_RUN, "mode": "review"}) == "review_mode"


def test_a_fired_operator_stop_is_a_stop():
    state = {**MID_RUN, "operator_stop_after_phase": {"phase": "x", "status": "fired"}}
    assert run_continue.continuation_block(state) == "operator_stop_after_phase"


def test_a_finished_run_is_not_continued():
    done = {"phases": {k: {"status": "done"} for k in MID_RUN["phases"]}}
    assert run_continue.continuation_block(done) == "no_pending_phase"


def test_never_continues_into_phase_9():
    phases = {k: {"status": "done"} for k in list(MID_RUN["phases"])[:8]}
    phases["execution-management"] = {"status": "pending"}
    phases["closeout"] = {"status": "pending"}
    assert run_continue.continuation_block({"phases": phases}).endswith("needs_a_person")


def test_unreadable_state_is_a_stop():
    assert run_continue.continuation_block({}) == "no_run_state"


# --- the dispatch ---------------------------------------------------------


@override_settings(**ON)
def test_ended_turn_with_pending_phases_gets_its_next_turn_as_the_owner():
    s = _run()
    res, dispatched = _judge(s, MID_RUN)
    assert res["action"] == "continued", res
    assert len(dispatched) == 1
    mid, actor = dispatched[0]
    assert actor is None  # the run's owner, like the post-deploy sweep
    user_turn = Message.objects.filter(session=s, role="user").order_by("-turn_index").first()
    assert user_turn.plaintext == "/ace:run trickleup-povgrad/20261214-1730 --no-evals"
    assert user_turn.sender_user == s.owner
    assert user_turn.content["auto_continue"]["after_turn"] == "turn-1"
    assert Message.objects.get(pk=mid).status == "pending"


@override_settings(**ON)
def test_a_second_sweep_does_not_continue_twice():
    s = _run()
    _judge(s, MID_RUN)
    # The new turn is not dispatched in this test (start_turn is mocked), so the
    # latest assistant message has no canopy turn: canopy does not own it yet.
    res, dispatched = _judge(s, MID_RUN)
    assert res["action"] == "skipped"
    assert dispatched == []


@override_settings(**ON)
@pytest.mark.parametrize("status", ["running", "queued", "failed", "cancelled", "lost"])
def test_only_a_done_turn_is_continued(status):
    s = _run()
    res, dispatched = _judge(s, MID_RUN, status=status)
    assert res["action"] == "skipped"
    assert dispatched == []


@override_settings(**ON)
def test_a_turn_that_ended_long_ago_is_never_revived():
    s = _run()
    res, dispatched = _judge(s, MID_RUN, finished_ago=run_continue.CONTINUE_WINDOW_SECONDS + 60)
    assert res["reason"] == "turn_ended_too_long_ago"
    assert dispatched == []


@override_settings(**ON)
def test_a_blocked_run_is_left_for_a_person():
    s = _run()
    state = _with(MID_RUN, **{"commcare-setup": {"status": "blocked", "verdict": "blocker"}})
    res, dispatched = _judge(s, state)
    assert res["action"] == "skipped"
    assert dispatched == []
    assert not Message.objects.filter(session=s, role="assistant", status="pending").exists()


@override_settings(**ON)
def test_a_final_message_reporting_a_blocker_is_left_for_a_person():
    s = _run(text="[BLOCKER] Nova refused the save; operator must re-auth.")
    res, dispatched = _judge(s, MID_RUN)
    assert res["reason"] == "final_message_reports_blocker"
    assert dispatched == []


@override_settings(**ON)
def test_stops_after_repeated_continues_that_moved_nothing():
    s = _run()
    fp = run_continue.fingerprint(MID_RUN)
    for i in range(run_continue.MAX_NO_PROGRESS):
        Message.objects.create(
            session=s, turn_index=10 + 2 * i, role="user", status="complete",
            content={"text": "/ace:run", "auto_continue": {"fingerprint": fp}},
        )
        Message.objects.create(
            session=s, turn_index=11 + 2 * i, role="assistant", status="complete",
            content={"text": ""}, canopy_turn_id=f"turn-{i + 2}",
        )
    res, dispatched = _judge(s, MID_RUN)
    assert res["reason"] == "no_progress"
    assert dispatched == []
    # ...but progress resets the count.
    moved = _with(MID_RUN, **{"commcare-setup": {"status": "done"}})
    res, dispatched = _judge(s, moved)
    assert res["action"] == "continued"


@override_settings(**ON)
def test_a_dispatch_failure_is_reported_not_raised():
    from apps.canopy.run_dispatch import DispatchError

    s = _run()
    a, b, c, d = _canopy()
    with a, b, c, d, \
            mock.patch.object(run_continue, "read_run_state", return_value=MID_RUN), \
            mock.patch("apps.canopy.run_dispatch.start_turn",
                       side_effect=DispatchError("canopy 502")):
        res = run_continue.continue_ended_run(s)
    assert res == {"slug": s.slug, "opp_run_id": s.opp_run_id,
                   "action": "failed", "reason": "canopy 502"}


def test_inert_when_canopy_execution_is_off():
    s = _run()
    res, dispatched = _judge(s, MID_RUN)
    assert res["reason"] == "not_canopy_dispatched"
    assert dispatched == []


# --- a fresh run's id, adopted once ACE creates it --------------------------


def _fresh(created, ws=None, slug="trickleup-povgrad"):
    from apps.workspaces.models import Workspace

    user = User.objects.create_user(email=f"o{next(_SEQ)}@dimagi.com")
    ws = ws or Workspace.objects.create(slug=f"ws{next(_SEQ)}", display_name="w", created_by=user)
    s = Session.create_with_owner(owner=user, title="t", opp_slug=slug, workspace=ws,
                                  canopy_session_id="sess-1")
    Session.objects.filter(pk=s.pk).update(created_at=created)
    s.refresh_from_db()
    return s


def _record(*texts):
    """canopy's raw record of the session's turns, one text per turn."""
    blobs = iter(t.encode() for t in texts)
    return (
        mock.patch("apps.canopy.client.visitor_token",
                   return_value={"token": "t", "kind": "user"}),
        mock.patch("apps.canopy.transcripts.fetch_turn_transcript",
                   side_effect=lambda *a, **k: next(blobs)),
    )


def _adopt(session, folder_names, record=""):
    """Adopt with one canopy turn on the session whose record says `record`."""
    Message.objects.create(session=session, turn_index=1, role="assistant",
                           content={"text": ""}, status="complete", canopy_turn_id="turn-1")
    a, b = _record(record)
    with override_settings(**ON), a, b:
        return run_continue.adopt_run_id(session, folder_names=folder_names)


def _t(hhmmss):
    from datetime import datetime

    return datetime.strptime(f"20261214{hhmmss}", "%Y%m%d%H%M%S").replace(tzinfo=UTC)


def test_a_fresh_run_adopts_the_run_ace_created_after_it_started():
    s = _fresh(_t("172933"))
    got = _adopt(s, ["20261001-1929", "20261214-1730"],
                 record='{"text": "Created runs/20261214-1730/run_state.yaml"}')
    assert got == "20261214-1730"
    s.refresh_from_db()
    assert s.opp_run_id == "20261214-1730"


@pytest.mark.parametrize("record", [
    "",
    "Created runs/20261214-1735/run_state.yaml",
    "Created runs/120261214-17305/run_state.yaml",
])
def test_adoption_refuses_a_run_the_session_never_named(record):
    """A run started outside ace-web in the same minutes is not this session's."""
    s = _fresh(_t("172933"))
    assert _adopt(s, ["20261214-1730"], record=record) == ""
    s.refresh_from_db()
    assert s.opp_run_id == ""


def test_adoption_refuses_a_run_outside_the_window_or_already_claimed():
    s = _fresh(_t("172933"))
    assert run_continue.adopt_run_id(s, folder_names=["20261214-1900"]) == ""
    other = _fresh(_t("120000"), ws=s.workspace)
    Session.objects.filter(pk=other.pk).update(opp_run_id="20261214-1730")
    assert run_continue.adopt_run_id(s, folder_names=["20261214-1730"]) == ""


def test_adoption_refuses_when_two_starts_could_own_the_run():
    s = _fresh(_t("172933"))
    _fresh(_t("173100"), ws=s.workspace)
    assert run_continue.adopt_run_id(s, folder_names=["20261214-1732"]) == ""


def test_adoption_refuses_two_candidate_runs():
    s = _fresh(_t("172933"))
    assert run_continue.adopt_run_id(
        s, folder_names=["20261214-1730", "20261214-1745"]) == ""


@override_settings(**ON)
def test_a_fresh_run_is_continued_under_its_adopted_id_and_workspace():
    s = _fresh(_t("172933"))
    Session.objects.filter(pk=s.pk).update(created_at=timezone.now() - timedelta(minutes=5))
    s.refresh_from_db()
    rid = (timezone.now() - timedelta(minutes=4)).strftime("%Y%m%d-%H%M")
    Message.objects.create(session=s, turn_index=0, role="user", plaintext="/ace:run w/o",
                           content={"text": "/ace:run w/o"}, status="complete")
    Message.objects.create(session=s, turn_index=1, role="assistant", content={"text": ""},
                           status="streaming", canopy_turn_id="turn-1")
    _, record = _record(f"Created runs/{rid}/run_state.yaml")
    with record, mock.patch.object(run_continue, "_run_folder_names", return_value=[rid]):
        res, dispatched = _judge(s, MID_RUN)
    assert res["action"] == "continued", res
    assert res["opp_run_id"] == rid
    cmd = Message.objects.filter(session=s, role="user").order_by("-turn_index").first().plaintext
    assert cmd == f"/ace:run {s.workspace.slug}/trickleup-povgrad/{rid}"


# --- only runs ace-web itself started ---------------------------------------


@override_settings(**ON)
@pytest.mark.parametrize("command", [
    "/ace:step idea-to-pdd x", "/ace:runner x", "hello, can you /ace:run x", ""])
def test_a_session_not_started_as_a_run_is_never_continued(command):
    res, dispatched = _judge(_run(command=command), MID_RUN)
    assert res["reason"] == "not_started_as_a_run"
    assert dispatched == []


def test_only_runs_ace_web_sent_to_canopy_are_even_looked_at():
    from apps.workspaces.models import Workspace

    ours = _run()
    ws = Workspace.objects.create(slug="ours", display_name="w", created_by=ours.owner,
                                  drive_root_folder_id="root-ours")
    Session.objects.filter(pk=ours.pk).update(workspace=ws)
    never_sent, no_opp, elsewhere = _run(), _run(), _run()
    Session.objects.filter(pk=never_sent.pk).update(workspace=ws, canopy_session_id="")
    Session.objects.filter(pk=no_opp.pk).update(workspace=ws, opp_slug="")
    other = Workspace.objects.create(slug="other", display_name="w", created_by=ours.owner,
                                     drive_root_folder_id="root-other")
    Session.objects.filter(pk=elsewhere.pk).update(workspace=other)
    assert [s.pk for s in run_continue.candidates(ws)] == [ours.pk]
