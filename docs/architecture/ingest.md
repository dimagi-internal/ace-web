# Transcript ingest, cost & timing, structure view

ace-web turns Claude CLI `.jsonl` transcripts into three things: imported
`Session`/`Message` rows, a per-session cost & timing breakdown
(`Session.cost_breakdown`), and a hierarchical structure tree computed on read.
Start reading at `apps/ingest/parser.py` (JSONL → `CostEvent` stream), then
`apps/ingest/sources.py` (where a session's bytes live) and
`apps/ingest/live_ingest.py::recompute_cost_from_source` (the cost writer).

## Where transcripts come from

- **Upload** — `POST /api/ingest/upload` (`apps/ingest/api.py::upload`), driven
  by ACE's `/ace:upload-transcript` skill or the standalone `ace-upload` script
  (`apps/ingest/cli.py`, no Django import, reads `~/.ace/config.toml`).
  `process_ingest_upload` parses, aggregates, creates the `Session`
  (`source="upload"`), bulk-creates `Message` rows and stores the gzipped raw
  bytes on an `IngestUpload` row.
  - Workspace resolution: `ace_root_folder_id` (the workspace that claims that
    Drive folder; caller must be a member) or `workspace_slug` (needs
    content-write). The opp linkage fields must match `[A-Za-z0-9_.-]{1,64}`
    (`_OPP_FIELD_RE`).
  - Duplicates are refused with 409: same `cli_session_id`, or same
    `content_sha256`.
- **Canopy-executed runs** — ace-web does not run Claude; canopy's runner does
  (see `apps/canopy/`). Their per-turn transcripts are fetched from canopy and
  cached (below).
- **Local turns** — `store_session_transcript` appends a turn's raw JSONL to the
  session's local row and recomputes cost. It has no production caller today
  (ace-web executes no turns locally); it is kept for the local path and its
  tests.

## The transcript seam — `apps/ingest/sources.py`

Every read of transcript bytes goes through `read_session_transcript` /
`session_raw_jsonl`. **Nothing else touches `IngestUpload.raw_jsonl_gz`
directly.** Which source applies is a property of the session:

- `source="local"` row — an uploaded transcript or a locally executed turn.
  **Source of record: never refetched, never rewritten by the canopy path.**
- `source="canopy"` row — a cache of canopy's per-turn transcripts keyed by the
  turn ids it was built from (`canopy_turn_ids`). canopy is the source of
  record; deleting this row is safe.
- A session can have **both** (it ran locally, then was dispatched to canopy).
  The canopy row then holds the *composed* bytes: local prefix + every canopy
  turn in turn order. Overwriting the local row with canopy's bytes would
  destroy the prefix, which exists nowhere else — so the two are separate rows,
  and writers re-seat a specific row by source (`local_row`,
  `_newest_row(..., SOURCE_CANOPY)`), never `update_or_create(session=…)`
  (which raises `MultipleObjectsReturned` on two rows, or lands on the wrong
  one).

Cache rules (`refresh_canopy_cache`, `_cache_is_provisional`):

- **All-or-nothing compose.** If any turn's fetch fails, or a turn ace-web
  recorded as `complete` comes back empty, nothing is written — a cache holding
  turns 1..n-1 while claiming to be the whole run yields a silently low cost.
- **Provisional window.** canopy may append to an already-terminal turn, so a
  turn still running or finished within `TRANSCRIPT_SETTLE_SECONDS` forces a
  refetch regardless of the turn-id key.
- The cache is stale if the turn-id list changed or the composed bytes no
  longer start with the current local prefix.
- A canopy outage never 500s a read: `TranscriptRead` carries `raw`, a
  `reason` (`no-raw-jsonl` / `parse-failed` / `canopy-unreachable`) and
  `complete=False` when canopy holds bytes we could not get.

## Cost & timing — `Session.cost_breakdown`

- Aggregator: `apps/ingest/cost_aggregator.py::aggregate` (pure: no Django, no
  IO). Output shape: `SCHEMA_VERSION`, `totals`, and `phases[]` →
  `skills[]` → `invocations[]`; `_orchestration` and `_other` are reserved
  pseudo-phases. Read the code for field names.
- Phase/skill labels come from the ACE plugin registry
  (`apps/ingest/_common.py::skill_phase_index` →
  `apps/system/reader.py::get_skill_phase_index`), **never a hard-coded map**.
  `registry_lookup` retries without the `<namespace>:` prefix, because
  transcripts say `ace:idea-to-pdd` and the registry indexes `idea-to-pdd`.
- **Sidechain attribution.** Subagent turns (`isSidechain: true`) do not carry
  the parent's `tool_use_id`; their `parentUuid` points at the **assistant
  message that contained** the `Agent`/`Skill` `tool_use` block. So each open
  segment records `containing_msg_uuid`, and
  `cost_aggregator.py::_resolve_segment_for_sidechain` walks the `parentUuid`
  chain up to a matching segment (bounded by a `seen` set against loops);
  unmatched turns go to Orchestration. Dropping sidechain turns, or bucketing
  them into Orchestration, under-reports phase cost badly because most ACE
  work happens inside subagents. Pinned by
  `apps/ingest/tests/test_cost_aggregator.py::test_aggregate_attributes_sidechain_to_agent_segment`.
- **Wall time** rolls up as the union of intervals
  (`apps/ingest/_common.py::union_seconds`), not a sum — summing double-counts
  windows covered by both a skill segment and the orchestration span around
  it.
- **Pricing**: `apps/ingest/pricing.py` (USD per million tokens; refresh about
  twice a year — a table edit plus the "last refreshed" line). Models match by
  **longest prefix**, so keep the more specific keys (e.g. `claude-opus-4-5`)
  alongside broader ones. 5-minute vs 1-hour cache writes are priced from
  `usage.cache_creation` when present. An unknown model prices as `None` and
  sets `cost_is_partial`; tokens are still counted.
- Segments still open at end of stream close as incomplete.

### Who writes it

- `process_ingest_upload` sets it once, when it creates an uploaded session.
  An aggregator failure stores `{}` — **cost must never block an upload**.
- After that, the only writer is
  `apps/ingest/live_ingest.py::recompute_cost_from_source`, which derives cost
  from the seam (never from bytes a caller happens to hold). It is called when a
  canopy turn goes terminal (`apps/canopy/run_state.py::_recompute_cost`, with
  `force_refresh=True`, wrapped so cost can never fail a reconcile) and by
  `manage.py recompute_session_cost`.
- Two refusals, both logged at ERROR:
  - **incomplete read** — the figure would be short, not smaller; keep the
    stored one.
  - **smaller figure** (`_would_under_report`) — a session's cost only
    accumulates, so a drop means fewer bytes were read; keep the larger.
- `manage.py recompute_session_cost --slug <s> [--force] [--no-refresh]` is the
  deliberate escape hatch for a figure that was ever too high; it prints
  before/after for every row.

### Where it shows

- `GET /api/w/<ws>/sessions/<slug>/cost` (`apps/sessions/api.py::get_cost_breakdown`)
  returns the stored field.
- The Opp Workbench cost chip (`frontend/src/hooks/useOppCostRollup.ts`,
  `frontend/src/components/opps/CostRollupCard.tsx`) has **no backend**:
  `frontend/src/api/costs.ts::getOppCostRollup` throws because there is no
  per-opp rollup endpoint, and the hook degrades to "no data". Building the
  rollup needs a new endpoint.

## Structure view

Page `/w/<ws>/chat/<slug>/structure`
(`frontend/src/pages/SessionStructurePage.tsx`, components under
`frontend/src/components/structure/`); endpoint
`GET /api/w/<ws>/sessions/<slug>/structure`
(`apps/sessions/api.py::get_structure_tree`).

- The tree is **computed per request, never stored**:
  seam bytes → `parse_session_bytes` → `structure_aggregator.aggregate`.
  It shares helpers with the cost aggregator via `apps/ingest/_common.py`.
- **ETag** is `v{SCHEMA_VERSION}:sha256(raw)` over the bytes actually served,
  and `If-None-Match` returns 304. Any change to the tree's shape **must bump
  `apps/ingest/structure_aggregator.py::SCHEMA_VERSION`**, or browsers keep
  serving the old shape from 304s.
- No bytes, or a parse failure, returns `schema_version: 0` with
  `unavailable_reason` so the UI can show a hint instead of an error. A session
  uploaded before raw bytes were stored needs a re-upload via
  `/ace:upload-transcript`.
- Tree contract (the frontend dispatches on it; see the module docstring):
  `kind` ∈ `phase | skill | tool | parallel_group | direct_turn`; `status` ∈
  `ok | error | incomplete`, and an error anywhere marks its ancestors as error;
  a `parallel_group` wraps two or more tools issued in one assistant turn.
- Phase boundaries come from `Skill`/`Agent` dispatches and from the
  orchestrator's `TaskCreate` subjects of the form `Phase N: <skill>`
  (`_PHASE_SUBJECT_RE`) — the only signal for phases the orchestrator runs
  inline.
