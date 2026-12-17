"""Pydantic schemas for the /api/opps surface.

Mirrors the existing payload shape produced by `apps/opps/sync.py`
and consumed by `frontend/src/api/opps.ts` + `types.ts`. Field names
match what the frontend expects so the schema can be introduced
without a frontend rewrite in this phase.
"""
from __future__ import annotations

import datetime as dt
from typing import Annotated, Literal

from pydantic import ConfigDict, EmailStr, Field, model_validator

from apps.common.schemas import StrictModel

# --- Identifiers -------------------------------------------------------

PhaseId = str  # e.g. "idea-to-design", "scenarios-and-acceptance"
SkillId = str  # plugin-declared skill slug
RunId = str  # e.g. "run-001"

# --- Cards / snapshots -------------------------------------------------


class OppCardOut(StrictModel):
    slug: str
    title: str
    current_phase: PhaseId | None = None
    current_skill: SkillId | None = None
    run_count: int = Field(ge=0)
    last_run_id: RunId | None = None
    # None when the opp has no completed run yet (idea-only / pre-run opps).
    # Previously serialised as the Unix epoch, which the frontend rendered
    # as "last 12/31/1969" on the workspace opps list (#466).
    updated_at: dt.datetime | None = None


class StepArtifactOut(StrictModel):
    id: str  # Drive file_id
    name: str
    mime_type: str
    size_bytes: int | None = None
    url: str | None = None  # web view link, may be null for unshared files
    is_text: bool
    preview: str | None = None


class VerdictOut(StrictModel):
    skill: SkillId
    phase: PhaseId
    kind: Literal["quick", "deep", "monitor"]
    score: int = Field(ge=0, le=100)
    verdict: Literal["pass", "warn", "fail"]
    rationale: str
    decided_at: dt.datetime


class GateOut(StrictModel):
    skill: SkillId
    decision: Literal["approved", "rejected", "pending"]
    decided_by: str | None = None
    decided_at: dt.datetime | None = None
    note: str | None = None


class JudgeOut(StrictModel):
    """A step's eval verdict, in the shape the Workbench eval panel renders.

    Mirrors ``apps.opps.serializers.serialize_judge`` (the legacy
    opp-detail payload has carried exactly this for a long time) so both
    surfaces agree. ``criteria`` is free-form: rubrics differ per skill
    and grow over time, and the panel renders whatever rows it finds.

    Deliberately not ``VerdictOut``: that has nowhere to put ``criteria``
    and would force us to invent a ``kind`` the verdict file doesn't
    declare.
    """

    model_config = ConfigDict(extra="allow", from_attributes=True)

    score: float | None = None
    score_pct: float | None = None
    passed: bool | None = None
    evaluated_at: str | None = None
    criteria: dict = {}
    rationale: str = ""


class StepSnapshotOut(StrictModel):
    skill: SkillId
    phase: PhaseId
    status: Literal["pending", "in_progress", "complete", "skipped", "failed"]
    artifact_count: int = Field(ge=0)
    artifacts: list[StepArtifactOut]
    verdicts: list[VerdictOut]
    # The step's eval verdict. Populated for every step; the eval panel
    # reads this. `verdicts` above stays empty (see _snapshot_to_dict).
    judge: JudgeOut | None = None
    gate: GateOut | None = None
    preview: str | None = None


class ScorecardOut(StrictModel):
    score: int = Field(ge=0, le=100)
    verdict: Literal["pass", "warn", "fail"]
    rationale: str
    trend: list[int]  # historical scores by run
    decided_at: dt.datetime


class OppRunOut(StrictModel):
    run_id: RunId
    label: str
    started_at: dt.datetime
    finished_at: dt.datetime | None = None
    is_active: bool
    scorecard: ScorecardOut | None = None


class OppSnapshotOut(StrictModel):
    slug: str
    title: str
    runs: list[OppRunOut]
    active_run_id: RunId | None = None
    steps: list[StepSnapshotOut]
    pending_gates: list[SkillId]
    scorecard: ScorecardOut | None = None
    updated_at: dt.datetime


# --- Create / Update ---------------------------------------------------


class OppCreateIn(StrictModel):
    """Request body for POST /w/{workspace_slug}/opps."""

    title: str = Field(min_length=1, max_length=128, description="Display name for the opp.")
    slug: str = Field(
        min_length=2,
        max_length=64,
        description=(
            "URL-safe identifier. Must match [a-z0-9][a-z0-9-]{0,62}[a-z0-9]. "
            "Validated against SLUG_RE in opp_creator."
        ),
    )
    idea: str = Field(default="", description="Initial idea text (idea.md content).")
    mode: str = Field(default="review", description="Opp mode: 'review' or 'auto'.")
    pdd: str = Field(default="", description="Optional pre-written PDD body.")


class OppPatchIn(StrictModel):
    """Request body for PATCH /w/{workspace_slug}/opps/{slug}.

    All fields are optional — only set fields are applied.
    """

    title: str | None = Field(default=None, min_length=1, max_length=128)


# --- Fork --------------------------------------------------------------


class OppForkEditIn(StrictModel):
    """A single answer override to apply during fork.

    The forker finds the row by ``row_id`` in the source run's
    ``decisions.yaml``, sets its ``override`` to ``new_answer``, and
    marks ``status: overridden`` — matching the schema-v2 contract that
    ``decisions-sync`` uses. The original AI value remains in
    ``ai-default`` for audit trail; downstream phases on re-run see the
    effective value (``override`` if present else ``ai-default``).

    ``new_answer`` MAY be a string not already present in the row's
    ``options`` array; the forker appends it before setting ``override``,
    keeping the ACE strict-write invariant (``override ∈ options``)
    intact. ``override_reasoning`` is the human's free-text rationale,
    persisted alongside.
    """

    row_id: str = Field(min_length=1)
    new_answer: str
    override_reasoning: str = ""


class OppForkIn(StrictModel):
    """Fork request. The fork POINT is one concept with two spellings.

    Name a **phase** (``fork_at_phase``) to re-run it whole, or a **skill**
    (``fork_at_skill``) to keep that phase's earlier artifacts and re-run
    from that skill onward. Exactly one is required.

    Skill-granular forking existed on the old run-fork endpoint and was lost
    when ``apps/opps/fork.py`` was deleted in the multi-run simplification
    (2026-04-20). It depended on a ``steps/<NN>-<skill>/`` folder layout that
    no longer exists — the current layout is ``<N>-<phase>/<skill>_<role>.ext``
    — so it's re-implemented here against the artifact manifest's
    ``produced_by`` map rather than against folder names.
    """

    fork_at_phase: str | None = Field(default=None, min_length=1)
    fork_at_skill: str | None = Field(default=None, min_length=1)
    source_run_id: RunId | None = None
    edits: list[OppForkEditIn] = Field(default_factory=list)
    mode: Literal["keep-overrides-only", "keep-all"] = "keep-all"
    feedback: str | None = Field(default=None, max_length=8000)
    """Why this fork exists. Seeded as the first user-turn of the new run's
    working session, so the agent picking it up reads the intent instead of
    inferring it. Optional — an empty fork is legitimate."""
    requested_by: EmailStr | None = None
    """The HUMAN the authenticated caller is acting for — same rules as
    ``SeededRunIn.requested_by`` (apps/opps/attribution.py)."""

    @model_validator(mode="after")
    def _exactly_one_fork_point(self) -> OppForkIn:
        named = [
            n
            for n, v in (
                ("fork_at_phase", self.fork_at_phase),
                ("fork_at_skill", self.fork_at_skill),
            )
            if v
        ]
        if len(named) != 1:
            raise ValueError(
                "provide exactly one of fork_at_phase / fork_at_skill "
                f"(got {named or 'neither'})"
            )
        return self


class ForkCarriedOut(StrictModel):
    """What a SKILL fork carried out of the fork phase's source state
    (ace#2341). Mirrors ``apps.opps.opp_forker.ForkCarried``; the same
    payload is written to the fork's system audit turn.

    ``products_attributed`` is True when the plugin declared a product-key →
    skill map for the phase (``docs/phase-products-schema.json``, ace#2354);
    then ``products_keys_carried`` / ``products_keys_dropped`` are DOTTED
    paths (``synthetic.source``). It is False against a plugin predating the
    attribution, in which case the whole ``products`` block was carried and
    ``note`` says UNATTRIBUTED.
    """

    phase: str
    fork_skill: str
    status: Literal["pending", "in_progress"]
    steps_carried: list[str]
    steps_reset: list[str]
    steps_dropped: list[str]
    products_keys_carried: list[str]
    products_keys_dropped: list[str]
    products_attributed: bool
    source_state_read: bool
    note: str


class OppForkOut(StrictModel):
    slug: str
    run_id: RunId
    working_session_slug: str
    #: Set on a skill fork only; a phase fork carries no phase state.
    carried: ForkCarriedOut | None = None
    #: The authenticated actor that made the fork (truthful).
    initiated_by: str | None = None
    #: The human it was made for, when known (attribution).
    requested_by: str | None = None


class DecisionOverridesSaveIn(StrictModel):
    """Body for POST /{slug}/decision-overrides. Carries NO edits — the
    server reads the Redis shared buffer as the authoritative set, so a
    stale tab can't clobber another reviewer's concurrent edits."""

    source_run_id: RunId = Field(min_length=1)


ForkStatus = Literal["unknown", "counting", "copying", "finalizing", "done", "error"]


class ForkProgress(StrictModel):
    """Progress for an in-flight fork, as ``GET .../fork/status`` serves it.

    This is the ONLY shape ``apps.opps.opp_forker`` may emit through its
    ``progress_cb``. Before ace-web#734 the forker emitted ``copied`` /
    ``total`` / ``current`` / ``opp_slug`` instead, which this strict
    model rejects — so the status endpoint could never report anything
    but ``unknown`` while a fork was actively copying, and a caller whose
    POST hung had no way to learn which run had been created. Keep the
    producer and this model in lockstep; ``test_fork_run_state_first.py``
    validates every emitted payload against it.

    ``new_run_id`` is populated from the moment the run folder is minted,
    not just on ``done`` — recovering it is the whole point of polling.
    """

    status: ForkStatus
    progress: Annotated[float, Field(ge=0.0, le=1.0)] = 0.0
    files_total: int | None = None
    files_copied: int | None = None
    #: Path of the artifact currently being copied, for the UI's
    #: under-the-bar caption. Purely cosmetic.
    current: str | None = None
    error: str | None = None
    new_slug: str | None = None
    new_run_id: RunId | None = None


# --- Gate decision write -----------------------------------------------


class GateDecisionIn(StrictModel):
    """Request body for POST /w/{workspace_slug}/opps/{slug}/gates/{skill}."""

    decision: Literal["approved", "rejected"]
    note: str | None = None


# --- Public decision reactions -----------------------------------------


class DecisionReactionIn(StrictModel):
    """Body for POST /opps/public/{ws}/{slug}/runs/{run}/decisions/{id}/reactions.

    Members only, like editing: the commenter is the signed-in session
    user, so the body carries only the comment. Length ceilings live in
    ``apps.opps.reactions`` and are enforced there too.
    """

    comment: Annotated[str, Field(min_length=1, max_length=4000)]


class DecisionReactionOut(StrictModel):
    """What the page needs to render the reaction it just submitted."""

    feedback_ref: str
    record_slug: str
    item_id: str
    decision_id: str
    reviewer: str
    comment: str
    received_at: str


class DecisionEditIn(StrictModel):
    """Body for POST /opps/public/{ws}/{slug}/runs/{run}/decisions/{id}/edit.

    Members only: the identity is the SESSION's, so the body carries no
    name or email (the self-reported ``reviewer`` fields were removed with
    anonymous editing, 2026-10-03). Length ceilings are enforced again in
    ``apps.opps.decision_overrides`` — these are the cheap first pass.
    """

    value: Annotated[str, Field(min_length=1, max_length=800)]
    reasoning: Annotated[str, Field(max_length=4000)] | None = None
    #: A CONFIRMATION of ``value`` (the answer already in force) rather than
    #: a change — recorded distinctly so the page can say "confirmed by".
    confirm: bool = False


class DecisionEditHistoryOut(StrictModel):
    """One superseded state of a decision row. Newest first."""

    override: str
    reasoning: str = ""
    decided_by_name: str = ""
    decided_by_verified: bool = False
    decided_at: str = ""
    confirmed: bool = False


class DecisionEditOut(StrictModel):
    """A decision's current human-set answer, as any reader sees it.

    Emails are not projected on the public payload; the NAME always is —
    attribution is the safety mechanism, so hiding it would defeat the
    model.
    """

    decision_id: str
    override: str
    reasoning: str = ""
    decided_by_name: str = ""
    decided_by_verified: bool = False
    decided_at: str = ""
    source_run_id: str = ""
    is_revert: bool = False
    #: True when this row records a reviewer confirming the value in force.
    confirmed: bool = False
    history: list[DecisionEditHistoryOut] = []


# --- Multi-run compare -------------------------------------------------


# --- Health probe ------------------------------------------------------


class OppHealthOut(StrictModel):
    """Response for GET /w/{workspace_slug}/opps/{slug}/health."""

    reachable: bool
    last_checked_at: dt.datetime
    error: str | None = None


# --- Seeded run --------------------------------------------------------


class SeededRunIn(StrictModel):
    """Request body for POST /w/{workspace_slug}/opps/{slug}/actions/seeded-run.

    Launches a first-class seeded run via **fork-then-resume** (ace#672): the
    action forks ``golden_run_id`` into a fresh run shaped so the phases below
    ``min(only)`` are ``done``/``verdict: seeded``, the listed ordinals are
    ``pending``, and every other phase from the fork point onward is
    ``skipped`` — then drives a plain ``/ace:run <slug>/<new_run_id>`` resume.
    The run is loop-blind; the ``/ace:iterate`` client observes its run_state.
    (The old ``--seed-from``/``--only`` flags were dropped — the headless runner
    ignored them.)
    """

    golden_run_id: RunId = Field(min_length=1)
    # Comma-separated phase ordinals to run, e.g. "3,4,6". The lowest is the
    # fork point; the ACE orchestrator's resume path enforces input deps. We
    # only enforce the shape here.
    #
    # "3,4,6" is the STANDARD spot-check shape — do not drop Phase 4. Phase 3
    # builds FRESH apps (new cc_app_id); Phase 6's device walk needs a LIVE
    # opportunity wired to those fresh app IDs, which only Phase 4
    # (connect-setup) mints. A "3,6" shape skips Phase 4, so Phase 6 has no
    # live opp for the fresh apps — it can only fall back to cached screenshots
    # and reports `incomplete` (and wastes ~20 min attempting a doomed AVD walk
    # first). 3,4,6 is the minimal shape that exercises Phase 6 live.
    only: str = Field(default="3,4,6", pattern=r"^\d+(,\d+)*$")
    # Seeded runs are the test/iteration harness, where the per-step LLM evals
    # (~7 min in Phase 3) are pure overhead: a `verdict: fail` doesn't gate or
    # halt the run — evals only produce a quality score + a pause summary, and
    # `--no-evals` cleanly yields `verdict: partial-evals-skipped`. So default
    # to skipping them; set false to force inline grading.
    skip_evals: bool = True
    # The HUMAN the authenticated caller is acting for (attribution; the
    # authenticated actor stays `initiated_by`). A human caller defaults to
    # themselves and may not name anyone else (400); an agent identity
    # (settings.ACE_AGENT_IDENTITIES, e.g. ace@dimagi-ai.com) passes the human
    # it is running for, and absent ⇒ nothing is recorded. apps/opps/attribution.py.
    requested_by: EmailStr | None = None


class SeededRunOut(StrictModel):
    """Response for POST /w/{workspace_slug}/opps/{slug}/actions/seeded-run.

    The run executes asynchronously (202); `assistant_message_id` is the turn
    the headless driver fills in. `run_id` is the new forked run the action
    minted (the `/ace:iterate` client observes `runs/<run_id>/run_state.yaml`
    directly — no post-launch folder-listing race).
    """

    session_slug: str
    assistant_message_id: int
    run_id: str
    #: The authenticated actor that started the run (truthful).
    initiated_by: str | None = None
    #: The human it was started for, when known (attribution).
    requested_by: str | None = None


# --- PovGrad library: Program design tab + start-run -------------------
#
# Spec: ace docs/superpowers/specs/2026-12-10-povgrad-library-app-and-ace-web-embed.md
# § 3 (the `start-run` host event payload) and § 4 (this endpoint).

LibraryDocKind = Literal["pdd", "common", "summary", "learn", "curriculum", "program-json"]

#: Cap on the summed markdown of one start-run (UTF-8 bytes). canopy caps a
#: host event at 1 MiB, so a real payload is well under this.
LIBRARY_RUN_MAX_BYTES = 2 * 1024 * 1024
LIBRARY_RUN_MAX_DOCUMENTS = 30


class _LibraryPayloadModel(StrictModel):
    # The payload is produced by a canopy app page we do not deploy. Ignore
    # fields it adds later rather than refusing every run until ace-web ships.
    model_config = ConfigDict(extra="ignore", str_strip_whitespace=True)


class LibraryDocumentIn(_LibraryPayloadModel):
    kind: LibraryDocKind
    title: str = Field(min_length=1, max_length=200)
    markdown: str = Field(min_length=1)


#: At most this many instrument source files on one start-run.
LIBRARY_RUN_MAX_SOURCE_FILES = 10


class LibrarySourceFileIn(_LibraryPayloadModel):
    """A published file behind an instrument the program uses (library 2.5.0):
    a Drive file the endpoint copies into the opp's ``inputs/``, where ACE's
    build checks a ``[FIXED]`` instrument against it (pdd-to-deliver-app
    Step 4k halts without it)."""

    block: str = Field(min_length=1, max_length=128)
    title: str = Field(default="", max_length=200)
    drive_file_id: str = Field(min_length=1, max_length=128, pattern=r"^[A-Za-z0-9_-]+$")
    name: str = Field(min_length=1, max_length=250)


class LibraryRunIn(_LibraryPayloadModel):
    """Body for POST /w/{ws}/opps/{slug}/actions/run — the library page's
    ``start-run`` host event payload, forwarded as-is, plus an
    ``idempotency_key`` the host page mints per click."""

    program_id: str = Field(min_length=1, max_length=128)
    program_name: str = Field(default="", max_length=200)
    program_version: str = Field(default="", max_length=64)
    library_version: str = Field(min_length=1, max_length=64)
    documents: list[LibraryDocumentIn] = Field(min_length=1)
    source_files: list[LibrarySourceFileIn] = Field(
        default_factory=list, max_length=LIBRARY_RUN_MAX_SOURCE_FILES)
    idempotency_key: str = Field(default="", max_length=128)
    #: Start even though a run for this opp started in the last 30 minutes
    #: (the person confirmed it after a ``run_recently_started`` refusal).
    force: bool = False

    @model_validator(mode="after")
    def _limits(self) -> LibraryRunIn:
        if len(self.documents) > LIBRARY_RUN_MAX_DOCUMENTS:
            raise ValueError(
                f"A run can carry at most {LIBRARY_RUN_MAX_DOCUMENTS} documents; "
                f"this one has {len(self.documents)}."
            )
        if not any(d.kind == "pdd" for d in self.documents):
            raise ValueError("The documents must include the program's PDD (kind 'pdd').")
        total = sum(len(d.markdown.encode("utf-8")) for d in self.documents)
        if total > LIBRARY_RUN_MAX_BYTES:
            raise ValueError(
                f"The documents total {total} bytes; the limit is {LIBRARY_RUN_MAX_BYTES}."
            )
        return self


class LibraryRunDocOut(StrictModel):
    kind: str
    title: str
    file_id: str


class LibraryRunOut(StrictModel):
    """202 response: the session the run executes in and where to watch it."""

    session_id: str
    run_url: str
    documents: list[LibraryRunDocOut] = []
    superseded_count: int = 0


class LibraryProgramIn(StrictModel):
    """PUT body: link the opp to a library program (``null`` unlinks)."""

    library_program_id: str | None = Field(default=None, max_length=128)
    #: The program's name and version as the library page names it (its
    #: ``link-program`` host event), for display only. Omitted: kept as known.
    library_program_name: str | None = Field(default=None, max_length=200)
    library_program_version: str | None = Field(default=None, max_length=64)


class LibraryProgramOut(StrictModel):
    """The opp's library link plus what the browser needs to frame the
    library's ``program`` page (all server-configured)."""

    library_program_id: str | None = None
    #: The linked program's name and version ("Smallholder Seasonal", "v0.7"),
    #: null until a start-run or a build read has told ace-web.
    library_program_name: str | None = None
    library_program_version: str | None = None
    #: "<name> <version>" for display; null when the name is not known yet.
    library_program_label: str | None = None
    canopy_base_url: str
    canopy_app: str
    canopy_workspace: str
    app_key: str
    library_url: str
    can_edit: bool


# --- PovGrad library: what a run was built from --------------------------
# GET /w/{ws}/opps/{slug}/library-build[?run_id=] — apps/opps/library_build.py


class LibraryBuildProgramOut(StrictModel):
    key: str
    name: str
    version: str
    status: str
    replaces: str | None = None


class LibraryBuildSettingOut(StrictModel):
    label: str
    text: str
    set: bool


class LibraryBuildComponentOut(StrictModel):
    name: str
    enabled: bool
    #: The chosen way of running it (the library's variant), when on.
    variant: str | None = None
    settings: list[LibraryBuildSettingOut] = []


class LibraryBuildPhaseOut(StrictModel):
    key: str
    label: str
    components: list[LibraryBuildComponentOut] = []


class LibraryBuildQuestionOut(StrictModel):
    title: str
    components: list[str] = []


class LibraryBuildCountsOut(StrictModel):
    components_on: int
    components_total: int
    settings_set: int
    open_questions: int


class LibraryBuildFileOut(StrictModel):
    id: str
    name: str
    url: str


class LibraryBuildOut(StrictModel):
    """The library program a run was built from (``run_id`` given), or the
    one the next run reads (no ``run_id``). ``found: false`` carries a plain
    ``reason`` and nothing else."""

    found: bool
    run_id: str | None = None
    reason: str | None = None
    #: True when a later build has moved this program into inputs/superseded/.
    superseded: bool = False
    #: When the build wrote the program file (Drive modifiedTime, ISO-8601).
    generated_at: str | None = None
    library_program_url: str = ""
    file: LibraryBuildFileOut | None = None
    program: LibraryBuildProgramOut | None = None
    library_version: str = ""
    phases: list[LibraryBuildPhaseOut] = []
    open_questions: list[LibraryBuildQuestionOut] = []
    counts: LibraryBuildCountsOut | None = None
