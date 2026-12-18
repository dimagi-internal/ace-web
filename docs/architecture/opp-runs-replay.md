# Opp runs: fork, clone, archive, replay and the per-run surfaces

What happens to a run after it exists: forking and cloning it, hiding it, replaying it, and the
per-run surfaces of the Phases screen (products and flow, output previews, viewers, QA decisions,
release readiness, run compare, decision lineage). Backend modules are all in `apps/opps/`; the
Phases screen is `frontend/src/components/views/` and `frontend/src/components/replay/`. The
Workbench basics (layout, reader, cache) are in [opp-workbench.md](opp-workbench.md).

## Forking a run (`opp_forker.py`)

A fork mints a new run id under the **same** opp and seeds it from an earlier run up to a fork
point (a phase, or a skill inside a phase). The module docstring is the contract; the rules that
bite:

- **`run_state.yaml` is written first**, right after the run folder is created and before any
  copy — it depends on nothing the copy produces, and it is what makes the folder a resumable run.
  An interrupted fork leaves a resumable-but-incomplete run, never an unrunnable pile of files.
- **`POST …/{slug}/fork` blocks for the whole copy.** A caller whose POST times out must poll
  `GET …/fork/status`, never retry (a retry mints a second partial fork). Status reports
  `new_run_id` from folder creation onward and `status: error` with the run id it left behind on a
  Drive failure. Progress is written under both the `(slug, source_run_id)` key and a per-opp
  `_latest` alias (`views_write.py::_fork_progress_key`), because a poll without
  `?source_run_id=` reads the alias.
- **`ForkProgress` (`schemas.py`) is a `StrictModel`; the forker emits exactly its field names**
  through one `_Progress.emit()`. `test_fork_run_state_first.py` runs the real forker → real cache
  callback → real endpoint; keep a producer→consumer test for any strict response model, because
  a hand-written payload in the model's shape tests nothing. The frontend takes `ForkProgress`
  from the generated OpenAPI types (`frontend/src/api/opps.ts`), so a schema change breaks `tsc`.
- **Kept phases carry their `products` block** out of the source `run_state.yaml` (the forker
  synthesizes everything else). `products` is the one typed handoff in run_state; without it every
  pre-fork phase reads `done` while the first phase that runs cannot find what they built. Only
  `done` phases carry it; a phase at/after the fork mints its own. Best-effort read.
- **A skill fork carries the fork phase's earlier STATE, not just its files**
  (`_skill_fork_phase_block`): lower-ordinal `steps.<skill>` verbatim; the fork skill and later
  reset to `pending`; an unplaceable step is DROPPED and named (a stray `done` skips work, a stray
  file only costs a copy — the opposite of the file rule on purpose). `products` are trimmed by
  the plugin's product-producer map (`skills.product_producers`,
  `_trim_products_by_attribution`); a key the map doesn't cover is kept and named, and with no map
  the whole block is carried and marked UNATTRIBUTED — never dropped silently, never guessed.
  Phase `status` becomes `in_progress` with `verdict` / `completed_at` / `summary_artifact`
  OMITTED (the plugin's validator rejects `verdict: null`), plus a `fork_note`. The endpoint echoes
  `OppForkOut.carried`.
- **`decisions.yaml` is carried whole** (`_rewrite_decisions_yaml`): answer edits passed to the
  fork are applied first, human-ruled rows (`overridden` / `human-decided`) stay live, and every row
  the fork does not keep live is RETIRED as superseded history (`_retire_decision_rows`), never
  dropped — so the re-run's rows become the live ones. Which AI rows stay live depends on the fork
  mode (see the module's mode comment).
- **Pre-fork `screenshots/` and `videos/` are not copied** (`_MEDIA_SUBTREES_SKIPPED_BEFORE_FORK`):
  nothing later reads them and the training deck references them by file id into the source run,
  which a fork never deletes. Scoped to phases strictly before the fork point; the file counter
  honours the same rule or progress never reaches 1.0. `previews/` IS copied (same outputs).
- Screenshots of a FORK are therefore read through its `forked_from` lineage.

## Cloning a run into another workspace (`run_cloner.py`, `clone_api.py`)

`POST /api/w/{ws}/opps/{slug}/runs/{run}/clone {to_workspace}` copies one run whole into the
target workspace's Drive root under the same run id — the ace-web half of
`/ace:clone-to-new-workspace`. Tenancy schema and the per-opp tenancy record:
[workspaces.md](workspaces.md).

- **Owner of BOTH workspaces**; a target the caller can't see is a 404 (existence never leaks).
- **202 and a background thread** — callers poll `GET …/runs/{run}/clones` until `done` / `error`.
  One Drive call per file makes an in-request copy exceed the load balancer timeout.
- **Not a fork:** every phase folder is copied, screenshots and videos included, except ACE's email
  records (`comms-log`, `_skip_run_child`). `run_state.yaml` first, as in a fork. The first clone
  of an opp into a workspace also copies the opp-level allowlist `_OPP_LEVEL_FILES` (the opp root
  also holds ACE's working notes); the target `OppWorkspace` gets the **target** workspace's
  default tenancy.
- **The source run is never written to.** The record is a `RunClone` row
  (`apps/workspaces/models.py`).
- **Re-POST over a failed or stalled clone resumes** (an `error` record, or `copying` with no
  progress for `_STALE_AFTER`), adopting what already landed (`RunClone.id_map`). Copies run on a
  bounded pool; an ambiguous 5xx is looked at before retry (`_Copier._copy_one`).
- **Copies are repointed at themselves**: `_point_state_at_copies` rewrites every source Drive id
  in the copied YAML, text files and Google Docs (`_rewrite_kind`) to the clone's copy, and
  `_carry_link_sharing` gives each copy its original's anyone-with-link role — `files.copy` carries
  neither, so without it the clone's page opens the source workspace's files and previews whose ids
  are outside the run tree vanish.
- The copied `products` still point at the source tenancy's external assets until ACE's clone
  command rebuilds them system by system.
- The target workspace's opp cache is cleared after a clone (a new child of the root is the
  Changes-feed blind spot).
- **Release** (`POST …/runs/{run}/release`, owner) records reviewers on a `RunRelease` row and can
  forward the source run's public summary link to the released clone — see
  [public-summary.md](public-summary.md). The Workbench shows internal users a "copied to" banner
  instead of redirecting.

## Archiving (`archive.py`)

An archived run is an `ArchivedRun` row and nothing else — Drive and every external system are
untouched. It is hidden from the opp list, the Runs tab / snapshot `runs`, `GET …/runs` and the
activity feed; its files, public summary and direct links keep working (`get_run` and the snapshot
by `run_id` are deliberately unfiltered; the snapshot reports `archived_run_ids` for the Unarchive
banner). Filtering is applied after the snapshot/card caches, so archiving shows on the next read
with no Drive rebuild. `POST`/`DELETE …/runs/{run}/archive` need content-write;
`GET …/opps/archived-runs` is registered before `/{slug}` so it isn't read as a slug. Page:
`/w/<slug>/archive`.

## Run replay (`replay.py`, `components/replay/`)

Replay is a mode of the Phases screen, not a separate player: a step-through of a saved run, one
beat at a time (enter a phase, start a skill, finish one). Keys: → / ← step, Play advances every
1.5s, R restarts, Esc exits. Off by default, fetched lazily
(`GET /api/w/<ws>/opps/<slug>/runs/<run>/replay`), then warms every step's detail in the
background so stepping never waits on Drive. It is the real tool replaying itself because a
bespoke player is a second rendering that drifts.

- **The honesty rule: nothing the cursor hasn't reached may be shown, and nothing is shown that
  the run cannot source.** `asOfCursor` withholds verdict, QA, artifacts and preview; every surface
  that SUMMARISES steps (phase tiles' "n/m done" + mean, the panel header) reads the as-of-cursor
  map `shownStepsByPhase`, never the real one. `isPhaseRunning` stays on REAL steps (it locks
  decision editing during a live run). Missing data is "unavailable, with a reason", never filled.
- **No clock and nothing time-proportional** — runs span hours with long idle gaps, so timed
  playback mostly shows nothing changing. The step track gives every phase an EQUAL share of the
  width (its steps subdivide it) so short phases keep legible names. The payload still computes
  timing fields the UI doesn't read; removing `RunDetail.phase_timings` needs a `_KEY_VERSION`
  bump.
- **No token or cost readout anywhere in replay**: audiences don't read tokens, and a per-phase
  ledger discloses ACE's cost structure to rooms that are often AI companies.
- Decisions land when their skill finishes (a decision with no skill lands with its phase's last
  step); editing is off during replay.
- Phase colours are `--replay-phase-1..10` at `:root` / `.dark`; glossary terms
  (`frontend/src/lib/glossary.ts`) get hover definitions wherever phase, skill and product names
  render.

## What the run built: products and flow

- **Products:** the snapshot carries `current_run.products` — `run_state`'s
  `phases.<phase>.products.*` flattened by `run_products.py`. It WALKS the blocks (any mapping with
  a locator is an item), so a new product shows up without code. `producer` comes from the plugin's
  attribution (`skills.resolve_product_producer`); `nova_url` is never surfaced; known drift
  shapes are handled explicitly. De-duplicated keys are kept as `aliases` so an index can name
  either.
- **`featured`** marks what the public summary puts in front of a reader (PDD, work order, apps,
  Connect opportunity, training pack, chatbot, dashboards, walkthroughs, solicitation, …). In replay
  only a featured output pops up as it is built — except the apps, which pop up when Phase 6
  photographs them; everything else stays in the rail. There is one replay mode.
- **`reveal_seq`:** each product becomes visible at its producer's `step_end`, else its phase's last.
- **The right rail is the run's FLOW, always** (`FlowChain` in
  `components/replay/FlowPanel.tsx`): every phase, a card per step with what it built and, opened,
  its inputs (↑ jumps to the step that made one) and outputs. Source:
  `GET …/runs/{run}/flow` (`replay.build_flow`) — the plugin manifest's declared
  `producedBy` / `consumedBy`, not a trace. Outside replay (`PhaseRail`) it shows the WHOLE run and
  scrolls to the phase picked on the left; it never narrows to the selected phase (the middle pane
  does that). In replay (`ReplayFlow`) the chain grows beat by beat.

## Output previews (`output_previews.py`, `preview_gaps.py`)

**Every output is either a doc the page draws or has screenshots.**

- A preview lives with the phase that BUILT the output, whoever took it:
  `<run>/<N>-<phase>/previews/<output-slug>/_previews.yaml` + PNGs (`<output-slug>` = the products
  key with each run of non-`[a-z0-9]` replaced by `-`). The index is authoritative (show exactly
  `items`, in order), stored as real YAML bytes (never a Doc), one writer per folder, and a
  re-capture replaces the folder's contents. Nothing goes under `products` for a preview (a
  `file_id` mapping there would read as an output).
- The reader uses the run-tree listing the loader already made and **keeps only ids IN the run
  tree** — the viewer serves any preview id, so that is the boundary. Older runs fall back to Phase
  6's `app-screenshot-capture_manifest.yaml`. An app's emulator frames beat the capture skill's HQ
  form-summary fallback.
- **Reveal:** a preview shows WITH its product, unless a STEP of the run took it (Phase 6's
  emulator walk → shown at that step, "Photographed"). A screenshot from the
  `output-preview-capture` utility (run at every phase end and run end) is a picture of the output,
  so where it was captured never delays it.
- **`GET …/runs/{run}/preview-gaps`** lists outputs that are neither viewable nor previewed, with
  the exact `output_key` an index must name and the `auth` that opens the URL (connect | labs | hq
  | ocs | google | public), plus `public_url` when one exists. It is the plugin's capture work list.
  "Viewable" is `artifact_view.is_viewable`, the same classifier the view endpoint dispatches on.
  Cards say "no screenshot yet" for a gap.

## Viewers (`artifact_view.py`, `frontend/src/components/viewers/`)

`ViewerProvider` opens any run file in-page via `GET …/artifacts/{id}/view`. **The id must belong
to the run** (step artifact, product file id, preview, or run-folder child), resolved against the
cached snapshot — that scan is the authorization boundary, as for download. Representation by real
MIME: Slides → PDF (drawn with pdf.js; nginx serves its `.mjs` worker through a dedicated location
because stock `mime.types` doesn't map `.mjs`), Sheets → CSV, prose Docs → markdown with Drive's
escapes undone, YAML/JSON Docs → text, media → bytes (size-capped), anything else → 415.

Every route that serves file bytes with a Drive-supplied type (download, view, simulation files and
assets) goes through `apps/common/served_files.py::harden`: `nosniff`, `CSP: sandbox` (not on PDFs,
which Chrome won't draw sandboxed), and HTML/XHTML/SVG/XML as `attachment`. The SPA reads them with
`fetch`, so neither header changes the viewer.

## QA shows the plugin's decision, not "missing"

The plugin's `skills/_qa-decisions.md` records every producer as `has QA`, `inline QA` (checks
itself as it works) or `NO QA` (by design). `apps/system/parsers.py::parse_qa_decisions` → system
overview `qa_decisions` → each step's `qa_policy`. Only two states are flagged: a QA skill that
recorded no result, and a QA "pass" that ran 0 checks. An eval with no score on a finished step
reads "no score"; ⏳ only while a step is running or pending.

## Release readiness (`release_readiness.py`)

The plugin's `validate-release-readiness` writes `<run>/release-readiness_verdict.yaml`
(schema_version 2) + `release-readiness_report.md`; **no other file name is read**. A READY verdict
carries `release_plan` — the exact ordered share actions `/ace:release` executes, and nothing else.
The module only reads: missing/unreadable → "not checked", never "ready"; a malformed part →
"not shown", never an error. Surfaced as `current_run.release_readiness` and
`components/opps/ReleaseReadinessBadge.tsx`: Ready = READY && !read_only && plan present; a READY
verdict without a readable plan shows "Re-validate".

## Run compare (`run_compare.py`)

`/w/<ws>/opps/<slug>/compare?base=<run>&head=<run>` (tick two runs on the Runs tab): what the later
run did differently — new decisions, decisions answered differently, new checks, then (collapsed)
anything dropped and a plain per-step verdict table.

- **Leads with what's NEW, not scores, and never frames better/worse.** A later run can pass fewer
  of its own checks because its graders got stricter; a score delta would put a red arrow on the
  better run. Says WHAT changed, never WHY.
- Answers compare ignoring case, spacing and trailing punctuation (`run_compare._same`).
- `api.py::load_run_compare` checks the loaded run id matches the requested one, because the
  snapshot loader falls back to the latest run for an unknown id. `build_run_compare` is pure, over
  two cached rich snapshots; superseded rows are ignored.

## Decision lineage (`decision_lineage.py`)

`GET /api/opps/public/<ws>/<opp>/runs/<run>/lineage[?scope=opp]`: the chain this run was built
from and, per live decision, an origin (`new` / `decided` / `carried` / `changed` / `reaffirmed` /
`human`) plus its value in each earlier run. The module docstring is the reference; the rules:

- **Chain resolution:** `clone.from` wins (a clone's copied `forked_from` names the SOURCE's
  parent), else `seeded_from` / `forked_from` + `forked_from_phase`, else a `RunClone` row.
- **A clone hop is transparent, not a run:** a clone's row takes its source's origin, Connect
  re-mints are not an event, a clone + its source are ONE history entry (`copied_to`), and
  `reaffirmed` means only a same-workspace re-run re-emitting a value. `scope=opp` reads the runs of
  every workspace the chain crosses.
- **Matching:** same id, then an id the log marks as replaced by it (`superseded_by` chains), then
  the retired `<id>-<run>` shape. Anything else is "no earlier match", never guessed.
- **Shaped per viewer** (`shape_for_viewer`): outsiders get the strip and badges in plain words
  (no run ids, no history); members get ids, history and `scope=opp`, and links only into
  workspaces they belong to. A workspace named by `clone.from` is data in Drive, so a run in a
  workspace the viewer isn't a member of is a label only: no run id, opp, history entry, earlier
  value or person from it (a clone's own entry, folded into its source, stays).
- The viewer-independent core is cached (`LINEAGE_CACHE_SECONDS`). UI:
  `components/opps/decisions/lineage/` on the Workbench run page and the summary's Decisions tab.
