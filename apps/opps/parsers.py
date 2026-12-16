"""Dataclasses for the ACE opp snapshot payload.

Used by ``apps.opps.sync`` (to build ``OppSnapshot`` from Drive folder
state) and ``apps.opps.serializers`` (to emit the frontend JSON envelope).

Before the drop-multi-run refactor, this module also housed YAML/JSONL
parsers for the structured Drive layout (opp.yaml, run.yaml, step.yaml,
judge.yaml, gates.jsonl). That layout was retired then revived in
0.11.0 (multi-run-per-opp). The current canonical layout is
``ACE/<slug>/opp.yaml`` + ``ACE/<slug>/runs/<run-id>/run_state.yaml``
(plus artifact subfolders). Older opps still carry ``state.yaml`` at
the opp root or inside ``runs/<id>/``; sync.py reads either via
``_find_state_file``. The parsers went with the original retirement;
the dataclasses stay because the snapshot envelope shape is unchanged.

Format reference: docs/architecture/opp-workbench.md § Folder layout.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

# --- Dataclasses for parsed manifests ---


@dataclass
class OppManifest:
    slug: str
    display_name: str
    created_at: str | None = None
    created_by: str | None = None
    labels: list[str] = field(default_factory=list)
    tags: list[str] = field(default_factory=list)
    current_run_id: str | None = None


@dataclass
class StepManifest:
    skill_name: str
    phase: str
    ordinal: int
    # pending | running | complete | judge-fail | qa-failed | error | skipped
    status: str
    started_at: str | None = None
    completed_at: str | None = None
    error: str | None = None
    preview_stats: dict = field(default_factory=dict)


@dataclass
class JudgeVerdict:
    score: float | None
    passed: bool | None
    evaluated_at: str | None
    criteria: dict = field(default_factory=dict)
    rationale: str = ""


@dataclass
class QAFailure:
    """One failed structural QA check.

    Mirrors the shape declared in ACE's ``lib/qa-types.ts`` (PR #146):
    every QA failure is severity=blocker and carries an ``auto_fix_hint``
    the orchestrator passes to the producer for regeneration.
    """

    check: str
    type: str  # static | llm
    detail: str
    auto_fix_hint: str


@dataclass
class QAResult:
    """Structural QA verdict on a producer artifact.

    Distinct from ``JudgeVerdict``: QA is binary (pass / fail / incomplete)
    and gates eval. If QA fails irrecoverably, the corresponding eval is
    skipped and JudgeVerdict.passed will be None / verdict 'incomplete'.

    See ACE PR #146 (``skills/_qa-template.md``) for the canonical
    contract; ``lib/qa-types.ts`` is the source-of-truth schema.
    """

    skill: str  # the QA skill that produced this (e.g. "idea-to-pdd-qa")
    target_skill: str  # the producer skill being checked (e.g. "idea-to-pdd")
    verdict: str  # pass | fail | incomplete
    ran_at: str | None = None
    capture_path: str | None = None
    checks_run: int = 0
    checks_passed: int = 0
    checks_failed: int = 0
    failures: list[QAFailure] = field(default_factory=list)
    auto_fix_attempted: bool | None = None
    auto_fix_attempts: int | None = None
    auto_fix_succeeded: bool | None = None


@dataclass
class Decision:
    """One row from the per-run decisions log.

    Mirrors the schema in ACE's ``lib/decisions-schema.ts`` (decisions-log
    framework, May 2026). Each row records a load-bearing default a phase
    skill applied — what was asked, what was picked, what alternatives
    were on the table, and whether the human reviewer overrode the default.

    See ACE ``docs/superpowers/specs/2026-05-08-decisions-log-design.md``
    for canonical field semantics. Lives at the run-folder root in
    ``decisions.yaml``, alongside ``run_state.yaml``.
    """

    id: str
    phase: str
    skill: str
    question: str
    ai_default: str
    override: str = ""
    options_considered: list[str] = field(default_factory=list)
    source: str = ""
    status: str = "ai-default"  # DECISION_STATUSES
    notes: str = ""
    # Human's rationale when status=overridden. Mirrors the AI's ``notes``
    # (which carries the AI's ``reasoning``) but for the override side.
    # Surfaces in the Workbench so the next human can see why the prior
    # human picked a different option than the AI default.
    override_reasoning: str = ""
    # v4 (ACE PRs #554/#555/#556, May 2026). ``evidence_basis`` records how
    # the AI grounded its default: ``stated`` (directly in the source),
    # ``inferred`` (extrapolated beyond it), or ``conflicting`` (resolves
    # disagreeing source signals). ``conflict_signals`` lists each competing
    # source reading; populated (≥2 entries) only when
    # ``evidence_basis == "conflicting"``. Legacy v3 rows have neither — the
    # reader defaults ``evidence_basis`` to ``stated`` so they render unchanged.
    # Canonical schema: ACE ``lib/decisions-schema.ts`` (v4 block).
    evidence_basis: str = "stated"
    conflict_signals: list[str] = field(default_factory=list)
    # The id of the row that REPLACED this one, when this row is history: a
    # later row corrected it in-run (ace#1421), or a fork retired it because
    # the fork re-runs its phase (ace#2582 / ace-web#848). "" for a live row.
    # A superseded row is never a live choice — the Phases decisions panel
    # folds it under its successor as an earlier version, and the public
    # summary drops it (``apps/opps/summary.py`` ``_read_decisions``).
    #
    # NOT carried by ``canopy_agent_runs`` (0.1.4's row parser drops the key),
    # so ``framework_reader.attach_superseded_by`` reads it ace-side.
    superseded_by: str = ""
    # Review-surface fields (ACE, 2026-10). All OPTIONAL — older logs lack
    # them and render without them. Like ``superseded_by`` these are not
    # carried by ``canopy_agent_runs``, so ``framework_reader`` reads them
    # ace-side (``attach_row_extras``); the public summary reads its own.
    #
    # ``review_ask: recommended-confirmation`` + ``confirm_reason`` put a row
    # in the summary's "Recommended to confirm before launch" group; ``plain``
    # is a one-line plain-language restatement; ``check_at`` /
    # ``correct_looks_like`` say where and how to verify it; ``audience``
    # (``partner`` | ``internal``, absent = partner) hides internal rows by
    # default; ``scope`` / ``enforcement`` describe rule rows.
    review_ask: str = ""
    confirm_reason: str = ""
    plain: str = ""
    # ``plain_question`` / ``plain_value`` (ACE docs/decisions-contract.md):
    # the partner-facing question and the display value. ``ai-default``
    # stays the exact option string; these only change what is SHOWN.
    plain_question: str = ""
    plain_value: str = ""
    check_at: str = ""
    correct_looks_like: str = ""
    audience: str = ""
    scope: str = ""
    enforcement: str = ""
    # The ask fields (ACE docs/superpowers/specs/2026-10-04-open-questions-
    # into-decisions-design.md): a decision whose default someone outside ACE
    # must confirm or answer. ``owner`` — who answers (``partner`` |
    # ``implementing-org`` | ``dimagi`` | free text); ``needed_by`` — the
    # lifecycle gate (``award`` | ``go-live`` | ``closeout`` | ``extension``);
    # ``answer_channel`` — where the answer arrives (``review`` |
    # ``solicitation:<question-id>`` | ``call``); ``revisit_when`` — one plain
    # sentence, only on a ``status: deferred`` row. ``review_ask`` gains
    # ``required-before`` (paired with ``needed_by``).
    owner: str = ""
    needed_by: str = ""
    answer_channel: str = ""
    revisit_when: str = ""
    # The run this row was carried in from (a fork / clone). Read so the
    # review surface can say where a carried row came from.
    inherited_from_run: str = ""


#: The optional review-surface fields on a decisions row, in one place so
#: the three readers (summary, framework_reader, serializer) can't drift.
DECISION_EXTRA_FIELDS: tuple[str, ...] = (
    "review_ask",
    "confirm_reason",
    "plain",
    "plain_question",
    "plain_value",
    "check_at",
    "correct_looks_like",
    "audience",
    "scope",
    "enforcement",
    "owner",
    "needed_by",
    "answer_channel",
    "revisit_when",
    "inherited_from_run",
)

#: Every ``status`` a decisions row may carry. ``human-decided`` is a ruling a
#: person made outright; ``deferred`` is "not needed for this pilot — revisit
#: when <revisit_when>". Anything else reads as ``ai-default``.
DECISION_STATUSES: tuple[str, ...] = ("ai-default", "overridden", "human-decided", "deferred")

RECOMMENDED_CONFIRMATION = "recommended-confirmation"
REQUIRED_BEFORE = "required-before"
NEEDED_BY_VALUES: tuple[str, ...] = ("award", "go-live", "closeout", "extension")

_REQUIRED_BEFORE_RE = re.compile(r"^required[- ]before\s*:?\s*(.*)$", re.IGNORECASE)


def normalize_decision_status(value: object) -> str:
    """A row's ``status``, or ``ai-default`` when it is not one ACE writes."""
    text = str(value or "").strip()
    return text if text in DECISION_STATUSES else "ai-default"


def _normalize_ask(out: dict[str, str]) -> None:
    """Fold ``review_ask: required-before: award`` into
    ``review_ask: required-before`` + ``needed_by: award``.

    The spec writes the gated ask both ways (a bare ``required-before`` paired
    with ``needed_by``, and the inline ``required-before: <needed_by>`` form);
    readers see one shape. An explicit ``needed_by`` wins over the inline one.
    """
    m = _REQUIRED_BEFORE_RE.match(out.get("review_ask", ""))
    if m is None:
        return
    out["review_ask"] = REQUIRED_BEFORE
    inline = m.group(1).strip().lower()
    if inline and not out.get("needed_by"):
        out["needed_by"] = inline


def decision_extras(raw: dict) -> dict[str, str]:
    """The optional review fields of one raw decisions.yaml row, as strings.

    A missing or non-scalar value reads as ``""`` — the row then renders
    exactly as an older log's would.
    """
    out: dict[str, str] = {}
    for key in DECISION_EXTRA_FIELDS:
        value = raw.get(key)
        if value is None or isinstance(value, (dict, list)):
            out[key] = ""
        else:
            out[key] = str(value).strip()
    _normalize_ask(out)
    return out
