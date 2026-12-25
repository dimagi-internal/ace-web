"""Wave-4 run-reader swap: the ace-side shim that routes the three opp-read
chokepoints (``load_opp`` / ``load_opp_card`` / ``list_opp_runs``) through the
framework's ``canopy_agent_runs.drive.store.DriveRunStore`` instead of ace's own
inline sync logic, then maps the storage-agnostic read model back onto ace's
legacy dataclasses via ``apps.opps.framework_map``.

Why a shim layer (and not a rewrite of sync.py): the chokepoint SIGNATURES +
return types are a load-bearing public contract (api.py, freshness_overlays.py,
serializers.py, the OppSnapshot/RunDetail/StepSnapshot/RunSummary field names).
This module keeps those identical while the *engine* underneath becomes the
framework lib.

What the framework supplies vs. what ace supplies
-------------------------------------------------
``DriveRunStore`` returns the run lifecycle read model (per-step STATUS, judge
verdicts, QA results, the run header: mode/current_phase/current_step/started_at
/derived run status). As of the wave-4 enrichment ace is a TRUE single reader:
the framework ``Artifact`` now carries ``ref`` (the Drive file id) + ``path``
(run-relative), and the framework ``Decision`` ported ACE's full decisions-schema
(``id`` / ``phase`` / ``options_considered`` / ``source`` /
``override_reasoning`` / ``conflict_signals``). Both map straight across in
``framework_map`` — there is NO second pass over the run tree to re-attribute
artifacts or re-load decisions.

Only the genuinely framework-unavailable Drive-identity / body fields are still
supplied ace-side (opp manifest, pdd body, folder ids, per-run phase progress +
last_actor), plus the one-line raw run-mode override (the framework canonicalizes
``mode`` to review|auto; ace keeps the literal run_state value).

Cache + file-id tracking: every Drive read the store issues goes through the
SAME client instance the chokepoint received — in production a
``CachedDriveClient`` wrapping a ``TouchedFileTracker``-aware client — so the
store's ``list_folder`` / ``list_files`` / ``get_content`` calls populate the
snapshot-cache reverse index exactly as the legacy reader did. For the flat
layout the synthetic-run adapter (``_FlatRunClient``) only fabricates the two
virtual ``runs/`` + ``r1`` folder listings; every *real* read still flows
through the wrapped client, so touched file-ids keep being captured.

Both Drive layouts are handled:
  * **multi-run** — ``<opp>/runs/<run-id>/`` — the store reads natively.
  * **flat (legacy)** — ``run_state.yaml`` at the opp root, no ``runs/`` — the
    opp folder is presented to the store as a single synthetic run ``r1`` via
    ``_FlatRunClient``.
"""

from __future__ import annotations

import logging

import yaml
from canopy_agent_runs.drive.store import DriveRunStore

from apps.opps import framework_map as fm
from apps.opps.attribution import creator_label
from apps.opps.drive_client import DriveClient, DriveFile, DriveUnreadable
from apps.opps.drive_export import read_prose
from apps.opps.output_previews import load_output_previews
from apps.opps.parsers import decision_extras, normalize_decision_status
from apps.opps.release_readiness import load_release_readiness

log = logging.getLogger(__name__)

FOLDER_MIME = "application/vnd.google-apps.folder"


# --------------------------------------------------------------------------- #
# store construction (ace's own manifest + skill registry, INJECTED)
# --------------------------------------------------------------------------- #
def build_store(
    client: DriveClient,
    root_folder_id: str,
    slug: str,
    overview: dict,
    skill_registry,
) -> DriveRunStore:
    """Build a ``DriveRunStore`` bound to ``root_folder_id`` with ace's live
    artifact manifest + skill registry injected (never the lib defaults, and
    never via Django settings — the lib stays Django-free)."""
    return DriveRunStore(
        client,
        root_folder_id,
        agent_slug=slug,
        manifest=list(overview.get("artifacts") or []),
        skill_registry=list(skill_registry),
    )


# --------------------------------------------------------------------------- #
# flat-layout synthetic-run adapter
# --------------------------------------------------------------------------- #
class _FlatRunClient:
    """Wrap a DriveClient so a FLAT opp folder (``run_state.yaml`` at the opp
    root, no ``runs/`` subfolder) reads to ``DriveRunStore`` as a single-run
    multi-run layout.

    The synthetic root (``ROOT``) contains one synthetic ``runs/`` folder
    (``RUNS``) whose only child ``r1`` IS the real opp folder. ``DriveRunStore``
    is constructed with ``root_folder_id=ROOT``; everything below ``r1`` is the
    real opp tree, so all real reads delegate to the wrapped client (preserving
    its caching + touched-file tracking). Only the two virtual folder listings
    are fabricated; no real Drive call is shadowed.
    """

    ROOT = "__flat_root__"
    RUNS = "__flat_runs__"
    RUN_ID = "r1"

    def __init__(self, inner: DriveClient, opp_folder: DriveFile) -> None:
        self._inner = inner
        self._opp_folder = opp_folder

    def _runs_df(self) -> DriveFile:
        return DriveFile(id=self.RUNS, name="runs", mime_type=FOLDER_MIME, web_view_link="")

    def _run_df(self) -> DriveFile:
        return DriveFile(
            id=self._opp_folder.id,
            name=self.RUN_ID,
            mime_type=FOLDER_MIME,
            web_view_link="",
        )

    def list_folder(self, folder_id: str) -> list[DriveFile]:
        if folder_id == self.ROOT:
            return [self._runs_df()]
        if folder_id == self.RUNS:
            return [self._run_df()]
        return self._inner.list_folder(folder_id)

    def list_files(
        self, folder_id: str, recursive: bool = False, page_size: int = 100
    ) -> list[DriveFile]:
        if folder_id == self.ROOT:
            return [self._runs_df(), self._run_df()] if recursive else [self._runs_df()]
        if folder_id == self.RUNS:
            return [self._run_df()]
        return self._inner.list_files(folder_id, recursive=recursive, page_size=page_size)

    def get_content(self, file_id: str, mime_type: str, *, export_as: str | None = None):
        return self._inner.get_content(file_id, mime_type, export_as=export_as)

    def get_file(self, file_id: str) -> DriveFile:
        return self._inner.get_file(file_id)

    def __getattr__(self, name: str):
        # Delegate the write + changes surface (unused by the read path) to the
        # wrapped client so the object still satisfies the DriveClient shape.
        return getattr(self._inner, name)


# --------------------------------------------------------------------------- #
# small Drive helpers (kept local so the shim doesn't hard-depend on sync's
# private helpers at import time — they're imported lazily where needed)
# --------------------------------------------------------------------------- #
def _find_child(files: list[DriveFile], name: str) -> DriveFile | None:
    for f in files:
        if f.name == name:
            return f
    return None


def _find_child_folder(files: list[DriveFile], name: str) -> DriveFile | None:
    f = _find_child(files, name)
    if f and f.mime_type == FOLDER_MIME:
        return f
    return None


def _read_state(client: DriveClient, run_children: list[DriveFile]) -> dict:
    state_file = _find_child(run_children, "run_state.yaml")
    if state_file is None:
        return {}
    try:
        data = yaml.safe_load(client.get_content(state_file.id, state_file.mime_type).content) or {}
    except yaml.YAMLError:
        log.warning("run_state.yaml is not valid YAML")
        return {}
    return data if isinstance(data, dict) else {}


def attach_row_extras(client: DriveClient, run_children: list[DriveFile], decisions) -> None:
    """Stamp each mapped ``Decision`` with the row fields canopy drops.

    ``canopy_agent_runs`` (pinned 0.1.4) parses ``decisions.yaml`` into a
    Decision with no ``superseded_by`` field — and none of the optional
    review fields (``parsers.DECISION_EXTRA_FIELDS``: ``review_ask``,
    ``plain``, ``audience`` …) — so a row a later row corrected (ace#1421),
    or one a fork retired (ace#2582, ace-web#848), reached the Phases
    decisions panel indistinguishable from a live choice. The public summary
    never had this bug only because it reads ``decisions.yaml`` itself
    (``summary._read_decisions``).

    One extra read of a file the store has just read through the SAME client,
    so on a warm ``CachedDriveClient`` it is a cache hit. Rows are matched by
    POSITION, using the store's own row filter (a mapping with a non-empty
    ``id``), because ids are not guaranteed unique in a hand-edited log; it
    falls back to matching by id if the two lists disagree. Best effort: any
    failure leaves every row live and un-annotated, which is what the panel
    showed before.
    """
    if not decisions:
        return
    f = _find_child(run_children, "decisions.yaml") or _find_child(
        run_children, "decisions.yml"
    )
    if f is None:
        return
    try:
        data = yaml.safe_load(client.get_content(f.id, f.mime_type).content) or {}
    except Exception:  # noqa: BLE001 — never cost the snapshot its decisions
        log.warning("decisions.yaml unreadable for superseded_by; rows stay live")
        return
    if not isinstance(data, dict):
        return
    raw = data.get("decisions")
    if raw is None:
        raw = data.get("rows")  # the store's legacy fallback key
    if not isinstance(raw, list):
        return
    rows = [r for r in raw if isinstance(r, dict) and str(r.get("id") or "").strip()]

    def _stamp(d, row: dict | None) -> None:
        row = row or {}
        d.superseded_by = str(row.get("superseded_by") or "").strip()
        # canopy's mapper keeps only the statuses it knows; the raw row is
        # the authority for ``human-decided`` / ``deferred``.
        if row.get("status"):
            d.status = normalize_decision_status(row.get("status"))
        for key, value in decision_extras(row).items():
            setattr(d, key, value)

    ids = [str(r.get("id")).strip() for r in rows]
    if ids == [d.id for d in decisions]:
        for d, row in zip(decisions, rows, strict=True):
            _stamp(d, row)
        return
    by_id = {str(r.get("id")).strip(): r for r in rows}
    for d in decisions:
        _stamp(d, by_id.get(d.id))


#: Back-compat name — the function used to stamp only ``superseded_by``.
attach_superseded_by = attach_row_extras


def _run_folders_and_states(
    client: DriveClient, runs_folder: DriveFile
) -> tuple[dict[str, str], dict[str, dict]]:
    """Walk ``runs/`` once and return ``({run_id: folder_id}, {run_id: state})``
    for every run folder that carries a ``run_state.yaml``.

    Uses the client's bulk fast paths when offered — one query for every
    run_state.yaml, then the bodies concurrently — falling back to the
    per-run walk otherwise.

    This loop is why the first round of batching produced NO measured
    improvement: ``store.list_runs`` had been optimised, but this function
    then repeated the identical 1+2N sequential walk on top of it, so the
    endpoint paid the cost twice and only one half had been fixed. The
    content reads did at least hit the cache the store had just warmed; the
    per-run ``list_folder`` calls did not, and N sequential round-trips was
    the whole remaining bill.
    """
    folder_by_run: dict[str, str] = {}
    state_by_run: dict[str, dict] = {}

    run_folders = [
        c for c in client.list_folder(runs_folder.id) if c.mime_type == FOLDER_MIME
    ]
    if not run_folders:
        return folder_by_run, state_by_run

    finder = getattr(client, "find_in_folders", None)
    bulk = getattr(client, "get_contents", None)

    if callable(finder) and callable(bulk):
        found = finder([f.id for f in run_folders], "run_state.yaml")
        by_folder = {f.id: f for f in run_folders}
        specs, file_to_run = [], {}
        for folder_id, state_file in found.items():
            if state_file is None:
                continue  # half-initialised run folder
            folder = by_folder.get(folder_id)
            if folder is None:
                continue
            folder_by_run[folder.name] = folder.id
            specs.append((state_file.id, state_file.mime_type))
            file_to_run[state_file.id] = folder.name
        for file_id, text in bulk(specs).items():
            run_name = file_to_run.get(file_id)
            if run_name is None:
                continue
            state_by_run[run_name] = _parse_state_text(text)
        # A run whose body failed to read is in the first map and not the
        # second: the caller marks it unreadable, so it is neither dropped
        # nor shown with an empty state as "queued".
        return folder_by_run, state_by_run

    for child in run_folders:
        run_children = client.list_folder(child.id)
        if _find_child(run_children, "run_state.yaml") is None:
            continue
        folder_by_run[child.name] = child.id
        state_by_run[child.name] = _read_state(client, run_children)
    return folder_by_run, state_by_run


def _parse_state_text(text: str) -> dict:
    try:
        data = yaml.safe_load(text) or {}
    except yaml.YAMLError:
        return {}
    return data if isinstance(data, dict) else {}


# --------------------------------------------------------------------------- #
# run-summary list (backs list_opp_runs + load_opp_card's runs_summary)
# --------------------------------------------------------------------------- #
def runs_summary_via_store(
    client: DriveClient,
    *,
    opp_folder: DriveFile,
    runs_folder: DriveFile,
    slug: str,
    overview: dict,
    skill_registry,
) -> list:
    """Return ace ``RunSummary`` rows (newest-first by run-id) for a multi-run
    opp, sourced from ``DriveRunStore.list_runs`` and mapped via
    ``framework_map.map_run_summary``.

    Per-run ``folder_id`` + raw ``run_state`` (the framework RunSummary lacks
    both) are supplied from a single ``runs/`` walk; phase-progress + last_actor
    are derived by the mapper through ace's own ``_derive_phase_progress`` so the
    list view stays parity-exact. ``mode`` is overridden to the raw run_state
    value (the framework canonicalizes it to review/auto)."""
    store = build_store(client, opp_folder.id, slug, overview, skill_registry)
    fw_summaries = store.list_runs(slug)
    folder_by_run, state_by_run = _run_folders_and_states(client, runs_folder)

    out = []
    for fw in fw_summaries:
        state = state_by_run.get(fw.id) or {}
        rs = fm.map_run_summary(
            fw,
            folder_id=folder_by_run.get(fw.id, ""),
            run_state=state,
        )
        _apply_legacy_summary_overrides(rs, state)
        rs.unreadable = fw.id in folder_by_run and fw.id not in state_by_run
        out.append(rs)
    out.sort(key=lambda r: r.run_id, reverse=True)
    return out


def _apply_legacy_summary_overrides(rs, state: dict) -> None:
    """Reconcile the framework RunSummary back to the legacy ace reader's exact
    values for the fields the framework reduces/canonicalizes:

      * ``mode`` — framework RunMode is review|auto; ace keeps the literal
        run_state value (e.g. ``default``).
      * ``current_phase`` / ``current_step`` — the framework header reads only
        ``current_phase`` / ``current_step``; ACE's older run_state uses bare
        ``phase`` / ``step``. Restore the legacy precedence.
      * phase-progress (``lifecycle_status`` / ``phases_*`` / ``latest_phase_done``)
        — re-derived via ace's own ``_derive_phase_progress`` against the
        (now-corrected) current_phase, since ``map_run_summary`` computed it
        from the framework's empty current_phase.
    """
    from apps.opps.sync import _derive_phase_progress

    rs.mode = state.get("mode")
    rs.current_phase = state.get("phase") or state.get("current_phase")
    rs.current_step = state.get("step") or state.get("current_step")
    progress = _derive_phase_progress(state, rs.current_phase)
    rs.lifecycle_status = progress["status"]
    rs.phases_total = progress["phases_total"]
    rs.phases_done = progress["phases_done"]
    rs.latest_phase_done = progress["latest_phase_done"]
    rs.phase_states = progress["phase_states"]
    rs.has_error_phase = progress["has_error_phase"]


def flat_runs_summary_via_store(
    client: DriveClient,
    *,
    opp_folder: DriveFile,
    slug: str,
    overview: dict,
    skill_registry,
) -> list:
    """Single-row ace ``RunSummary`` list for a FLAT-layout opp (the synthetic
    ``r1`` run), sourced from the store via ``_FlatRunClient``. Returns ``[]``
    when the opp has no ``run_state.yaml`` at its root."""
    flat_client = _FlatRunClient(client, opp_folder)
    store = build_store(flat_client, _FlatRunClient.ROOT, slug, overview, skill_registry)
    fw_summaries = store.list_runs(slug)
    if not fw_summaries:
        return []
    state = _read_state(client, client.list_folder(opp_folder.id))
    out = []
    for fw in fw_summaries:
        rs = fm.map_run_summary(fw, folder_id=opp_folder.id, run_state=state)
        _apply_legacy_summary_overrides(rs, state)
        out.append(rs)
    return out


# --------------------------------------------------------------------------- #
# full opp snapshot — multi-run layout
# --------------------------------------------------------------------------- #
def load_opp_run_via_store(
    client: DriveClient,
    *,
    opp_folder: DriveFile,
    run_id: str | None,
    runs_summary: list,
    slug: str,
    overview: dict,
    skill_registry,
):
    """Assemble an ``OppSnapshot`` for a specific run of a multi-run opp from
    ``DriveRunStore.get_run`` + ``framework_map.map_run_detail``, recovering the
    reduced field-groups ace-side."""
    from apps.opps.parsers import OppManifest
    from apps.opps.sync import OppSnapshot, _read_opp_yaml

    if run_id is None:
        target_id = runs_summary[0].run_id
    else:
        if not any(r.run_id == run_id for r in runs_summary):
            raise FileNotFoundError(f"run {run_id!r} not found under opp {slug!r}")
        target_id = run_id

    target = next(r for r in runs_summary if r.run_id == target_id)
    if target.unreadable:
        # Every step and artifact is read off this file; without it the page
        # would be a run in which nothing has happened.
        raise DriveUnreadable(f"run_state.yaml of run {target_id}")
    run_folder_id = target.folder_id

    store = build_store(client, opp_folder.id, slug, overview, skill_registry)
    fw_run = store.get_run(slug, target_id)

    run_children = client.list_folder(run_folder_id)
    state_data = _read_state(client, run_children)
    opp_folder_children = client.list_folder(opp_folder.id)

    # pdd.md / idea.md: prefer run folder, fall back to opp-root inputs/.
    pdd_file = (
        _find_child(run_children, "pdd.md")
        or _find_child(run_children, "idd.md")
        or _find_child(run_children, "idea.md")
    )
    if pdd_file is None:
        inputs_folder = _find_child_folder(opp_folder_children, "inputs")
        if inputs_folder is not None:
            inputs_children = client.list_folder(inputs_folder.id)
            pdd_file = _find_child(inputs_children, "pdd.md") or _find_child(
                inputs_children, "idea.md"
            )
    # `read_prose`, not a bare get_content: the PDD is a Google Doc and the
    # plain-text export drops its headings and emphasis, and callers render
    # this body as markdown, so a flattened body is a lie.
    pdd_body = read_prose(client, pdd_file) if pdd_file else ""

    rd = fm.map_run_detail(fw_run, folder_id=run_folder_id, run_state=state_data)
    attach_row_extras(client, run_children, rd.decisions)
    # Framework canonicalizes mode to review|auto; ace keeps the literal.
    rd.mode = state_data.get("mode") or rd.mode
    # Screenshots of the run's outputs. Reuses the recursive run-tree listing
    # the store has just made (cached), plus one read per preview index.
    rd.output_previews = load_output_previews(
        client,
        run_folder_id,
        lineage_folder_ids=_fork_lineage(client, state_data, runs_summary),
    )
    rd.release_readiness = load_release_readiness(client, run_children)
    # current_phase/current_step: mirror the legacy ``_load_opp_run`` exactly —
    # take them from the matching run-summary row (which already applied the
    # ``phase``/``step`` → ``current_*`` precedence).
    target_summary = next(r for r in runs_summary if r.run_id == target_id)
    rd.current_phase = target_summary.current_phase
    rd.current_step = target_summary.current_step

    opp_data = _read_opp_yaml(client, opp_folder.id)
    display_name = opp_data.get("display_name") or state_data.get("display_name") or slug
    opp_manifest = OppManifest(
        slug=slug,
        display_name=display_name,
        created_at=opp_data.get("created_at") or state_data.get("started_at"),
        created_by=opp_data.get("created_by") or creator_label(state_data),
        labels=[],
        current_run_id=target_id,
    )

    return OppSnapshot(
        opp=opp_manifest,
        pdd_body=pdd_body,
        opp_folder_id=opp_folder.id,
        current_run=rd,
        runs_summary=runs_summary,
    )


#: How far back a fork chain is followed for its screenshots.
_MAX_FORK_HOPS = 3


def _fork_lineage(client: DriveClient, state: dict, runs_summary: list) -> tuple[str, ...]:
    """Folder ids of the runs this run was forked from, nearest first
    (``forked_from`` in run_state, followed up to ``_MAX_FORK_HOPS``). Only
    runs of the same opp — ``runs_summary`` is this opp's run list."""
    folder_of = {r.run_id: r.folder_id for r in runs_summary}
    out: list[str] = []
    seen: set[str] = set()
    source = state.get("forked_from")
    while source and len(out) < _MAX_FORK_HOPS:
        source = str(source)
        folder_id = folder_of.get(source)
        if not folder_id or source in seen:
            break
        seen.add(source)
        out.append(folder_id)
        try:
            source = _read_state(client, client.list_folder(folder_id)).get("forked_from")
        except Exception:  # noqa: BLE001 — lineage is best effort
            break
    return tuple(out)


# --------------------------------------------------------------------------- #
# full opp snapshot — flat (legacy) layout
# --------------------------------------------------------------------------- #
def load_opp_flat_via_store(
    client: DriveClient,
    *,
    opp_folder: DriveFile,
    slug: str,
    overview: dict,
    skill_registry,
):
    """Assemble an ``OppSnapshot`` for a FLAT-layout opp (``run_state.yaml`` at
    the opp root, no ``runs/``). The opp folder is presented to
    ``DriveRunStore`` as a single synthetic run ``r1`` via ``_FlatRunClient``;
    artifacts + decisions come straight from the framework read model."""
    from apps.opps.parsers import OppManifest
    from apps.opps.sync import OppSnapshot

    opp_children = client.list_folder(opp_folder.id)
    state_data = _read_state(client, opp_children)

    # IDD→PDD rename transition: accept either primary-doc filename.
    pdd_file = _find_child(opp_children, "pdd.md") or _find_child(opp_children, "idd.md")
    # `read_prose`, not a bare get_content: the PDD is a Google Doc and the
    # plain-text export drops its headings and emphasis, and callers render
    # this body as markdown, so a flattened body is a lie.
    pdd_body = read_prose(client, pdd_file) if pdd_file else ""

    flat_client = _FlatRunClient(client, opp_folder)
    store = build_store(flat_client, _FlatRunClient.ROOT, slug, overview, skill_registry)
    fw_run = store.get_run(slug, _FlatRunClient.RUN_ID)

    rd = fm.map_run_detail(fw_run, folder_id=opp_folder.id, run_state=state_data)
    attach_row_extras(client, opp_children, rd.decisions)
    # Framework canonicalizes mode to review|auto; ace keeps the literal.
    rd.mode = state_data.get("mode") or rd.mode
    # Flat layout: the legacy ``_load_opp_flat`` reads current_phase/current_step
    # from the opp-root run_state's ``current_*`` keys only (no phase/step
    # fallback).
    rd.current_phase = state_data.get("current_phase")
    rd.current_step = state_data.get("current_step")

    opp_manifest = OppManifest(
        slug=slug,
        display_name=state_data.get("display_name", slug),
        created_at=state_data.get("started_at") or state_data.get("created"),
        created_by=creator_label(state_data),
        labels=[],
        current_run_id=_FlatRunClient.RUN_ID,
    )

    return OppSnapshot(
        opp=opp_manifest,
        pdd_body=pdd_body,
        opp_folder_id=opp_folder.id,
        current_run=rd,
        runs_summary=[],
    )
