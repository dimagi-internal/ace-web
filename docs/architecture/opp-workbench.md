# Opp Workbench (`apps/opps`)

The Opp Workbench is a read-through UI over the Google Drive folders the ACE plugin writes:
every skill of an ACE run, its artifacts, judge/QA verdicts, decisions and gates. Start in
`apps/opps/api.py` (the Ninja router; `load_rich_opp_snapshot` is the read path),
`apps/opps/framework_reader.py` (Drive → read model) and `frontend/src/pages/OppRunPage.tsx`.
Runs, forks, clones, replay and the per-run surfaces are in
[opp-runs-replay.md](opp-runs-replay.md); the partner-facing page is in
[public-summary.md](public-summary.md); per-opp tenancy is in [workspaces.md](workspaces.md).

## Drive is the source of truth

- **No ORM tables for opps, runs, steps or artifacts.** They are files under
  `<workspace.drive_root_folder_id>/<opp-slug>/`. ace-web's own rows are thin wrappers:
  `apps/opps/models.py::OppWorkspace` (display name, tags, tenancy, library link — display name
  and tags are DB-only and laid over the Drive manifest by
  `apps/opps/access.py::overlay_workspace_display_name`), `ArchivedRun`, the `Simulation*`
  tables, and `RunClone` / `RunRelease` in `apps/workspaces/models.py`.
- **The plugin owns the layout and the skill registry.** `apps/opps/skills.py` reads agent
  frontmatter and `lib/artifact-manifest.ts` from `ACE_PLUGIN_PATH` on first access and caches
  per process (tests that swap the path call `reset_cache()`); adding or renaming a skill is a
  plugin-only edit. File → skill attribution parses the same manifest
  (`apps/system/parsers.py`, `apps/system/manifest.py`).
- **Never write `run_state.yaml` from ace-web except where a module already owns that write**
  (fork, clone, gate recording). The plugin's phase write-back contract owns the file.

### Folder layout (the format reference)

```
<opp>/opp.yaml                 identity + durable Connect program ref (plugin-written)
<opp>/idea.md, pdd.md          seed docs (idd.md accepted as legacy pdd name)
<opp>/inputs/                  opp-level evidence pack; decision-overrides.yaml lives here
<opp>/feedback/                feedback-ledger records (incl. <date>-public-<reviewer>.yaml)
<opp>/simulations/<sim-id>/    time-based simulations (see below)
<opp>/runs/<run-id>/           one run (ids like 20260824-1404)
    run_state.yaml             what makes a folder a run: phases.<phase>.{status,steps,products}
    decisions.yaml             the decisions log (working artifact, never shared)
    <N>-<phase>/               per-phase artifacts; N is the phase ordinal
    <N>-<phase>/previews/<output-slug>/_previews.yaml + PNGs
<opp>/run_state.yaml           legacy flat single-run layout, read as a synthetic run "r1"
```

Per-opp files above `runs/` are shared by every run and never touched by a fork. The flat layout
is presented to the reader through `framework_reader._FlatRunClient`; older opps may still carry
`state.yaml` (`apps/opps/sync.py::_find_state_file`). The authoritative description of what each
file means is the plugin's `agents/orchestrator-reference.md`.

- **Pre-run is a valid state.** An opp folder with seed docs but no completed run (empty `runs/`
  or no `run_state.yaml`) renders an empty "No runs yet" shell, not a 404; the loader falls back
  to the flat reader and synthesises a placeholder `RunDetail`. Don't tighten the loader to
  require a real run. (A *named* run folder with no `run_state.yaml` is different: the public
  summary 404s it — see [public-summary.md](public-summary.md).)

### Everything ACE writes is a Google Doc

Whatever the filename says, ACE uploads files as Google Docs, and Drive's default `text/plain`
export drops `**bold**` and `#` headings and turns `-` bullets into `*`.

- Read prose (`*.md`) with `apps/opps/drive_export.py::read_prose`, which exports
  `text/markdown` and undoes Drive's markdown escapes (`\+`, …) via `unescape_markdown`.
- **The rule is name-gated, never global** (`prose_export_mime`): `run_state.yaml`,
  `decisions.yaml`, `opp.yaml` and `*_verdict.yaml` are Google Docs too, and a markdown export
  escapes their YAML (`\---`, `run\_id`) and breaks the parse.
- Readers that serve a file rather than parse it (artifact download) don't switch.
- A file ace-web writes for the plugin to parse back (e.g. a previews index) is uploaded as real
  bytes, never as a Doc.

## Reading a run

`apps/opps/sync.py::load_opp` / `load_opp_card` / `list_opp_runs` are the chokepoints;
`framework_reader.py` routes them through `canopy_agent_runs`' `DriveRunStore` and
`framework_map.py` maps its read model field-for-field onto the legacy dataclasses
(`OppSnapshot`, `RunDetail`, `StepSnapshot`, `RunSummary`). Keep the dataclass and serializer
shapes stable — they are the contract the frontend and OpenAPI read.

- **Step status comes from `run_state.yaml` content** (`phases.<phase>.steps.<skill>.status`),
  not from artifact presence. `run_state.yaml` is one existing file the plugin patches at every
  step transition, and the Changes feed reports edits to existing files reliably; new artifact
  files are exactly the blind spot below. It also carries states presence cannot (`running`,
  `skipped`/`no-op`, `pending` on a fork with carried artifacts). When adding a field that
  depends on "did skill X run", reach for the run_state map first. The framework collapses
  `qa-failed`/`error` into `failed`; `framework_map.py::map_step_snapshot` recovers which.
- **The store drops decision-row fields** (`superseded_by` and the optional review fields in
  `parsers.DECISION_EXTRA_FIELDS`). `framework_reader.py::attach_row_extras` re-reads
  `decisions.yaml` through the same client and stamps them back; best effort, failure leaves rows
  live and un-annotated.
- **Superseded decision rows are history, never live choices.** A row with `superseded_by` is
  folded under its successor on the Phases panel
  (`frontend/src/components/views/decisions/supersession.ts`), dropped from the public
  summary's counts and ignored by run compare.
- **Rich response shapes over strict Pydantic outputs.** The opps list, opp snapshot and runs
  list return `response={200: dict}` and let the `serialize_opp_*` shapes
  (`apps/opps/serializers.py`) flow through. Thin schemas silently drop fields the frontend
  renders and blank the page. Before tightening any of these endpoints, run
  `scripts/qa/labs_probe.py` to catch consumer-side fallout.
- `apps/opps/sync.py`'s scorecard reader picks up `scorecards/<date>-opp-eval-<variant>.md` and
  `scorecards/trend.md` for the run-level opp-eval scorecard + trend.

## The UI

- **Phases is the per-run view.** `pages/OppRunPage.tsx` has Phases + Runs only. A step's detail
  (artifacts, eval, chat) opens as a right-hand `components/views/StepDrawer.tsx`, addressed by
  `…/runs/<run>/steps/<skill>` (or `…/opps/<slug>/steps/<skill>` for the latest run); any
  `?view=` on such a link is ignored so old links still land.
- **The canopy page key stays `opp-workbench`** (`apps/canopy/grant.py`) — it is a contract
  name, not a tab.
- **Runs tab** (`components/opps/RunsTable.tsx`): one row per run with a per-phase track and deep
  links (public summary, Drive folder, Workbench). The run selector + `?run_id=` choose the
  active run.
- **"Discuss in chat"** (`StepChatPane`) seeds a canopy-hosted chat session
  (`createCanopySession`, with `opp_slug` / `opp_run_id` / `opp_step_skill` metadata); chat is
  canopy-hosted, never ace-web-hosted.
- **Transcript linkage:** `POST /api/ingest/upload` accepts optional `opp_slug` / `opp_run_id` /
  `opp_step_skill` multipart fields, so transcripts uploaded by the plugin's
  `upload-transcript` skill surface under the originating opp.

## Caching (Drive Changes API, no TTLs)

A cold load is 25–40 Drive calls. Assembled `OppSnapshot` / `OppCard` objects are cached
long-lived in Redis (`apps/opps/snapshot_cache.py`) and validated per request against Drive's
change feed (`apps/opps/drive_changes.py::observe`):

1. `observe` polls `changes.list` once with a Redis-stored pageToken (one per workspace) and
   returns changed file ids **plus each changed file's parent folders**
   (`drive_client.py::list_changes`);
2. `snapshot_cache.invalidate(changed)` drops every entry whose tracked ids intersect (a Redis
   reverse index; on an index miss it scans the workspace's entries' inline `file_ids`);
3. a hit is served (after freshness overlays); a miss cold-loads under a
   `touched_tracker.py::TouchedFileTracker`, which records every file and listed folder the walk
   saw as the entry's tracked set.

Rules:

- **Don't add a TTL or a debounce lock.** The per-request poll is deliberate: Drive's own
  propagation lag is the only staleness floor. Don't add a slug-hint shortcut that skips the poll
  on self-writes either; the brief self-write race is accepted.
- **Cold loads go through `snapshot_cache.cold_load_client(client)`** (a `CachedDriveClient`
  with `bypass=True`). The inner 30s-TTL `CachedDriveClient` (`drive_cache.py`) is in-load
  dedup, not a cache layer; without bypass a rebuild re-reads the stale content that triggered
  it. Don't remove `CachedDriveClient`.
- **Bump `_KEY_VERSION` in the same commit** that changes any cached dataclass shape
  (`StepSnapshot`, `OppSnapshot`, `OppCard`, `RunDetail`) **or** what a load walk visits/tracks.
  Pickled entries are shared across ECS tasks mid-deploy; a stale shape unpickles into 500s, and
  a narrower tracked set never receives the new invalidation signals. The ledger is pinned by
  `apps/opps/tests/test_snapshot_cache_version.py`; `drive_changes.py` has its own
  `_KEY_VERSION` for the pageToken key.
- **`workspace.pk` is the slug, not an int** — both modules key by `str(workspace.pk)`.
- **A 410 on the pageToken** fetches a fresh token and clears the workspace's whole cache
  (`snapshot_cache.clear_workspace`).
- **Never scope the feed to a shared drive (`driveId=`).** That requires shared-drive
  membership, and the service account is deliberately shared on the ACE folder only. The
  unscoped feed (`supportsAllDrives` + `includeItemsFromAllDrives`) reports the same files; a
  scoped feed 403s, `observe` swallows that as "no changes", and nothing ever invalidates.
  Pinned by `test_drive_changes.py::test_real_client_never_scopes_the_feed_to_a_shared_drive`.
- **Failure modes degrade to serving cache:** a failed `changes.list` returns no changes and
  logs a warning; Redis down means every request is a cold load.
- **Workspace scoping in the cache key is the access-control boundary.** The Redis is shared
  across tenants on labs; don't cross it and don't cache PII in snapshots.
- An explicit `?run_id=` naming the run the latest-run entry already holds reads through to that
  entry, so a first visit doesn't cold-load the same run twice.
- **Explicit refresh:** `GET …/opps/{slug}?refresh=true` (the Workbench Refresh button) and
  `…/preview-gaps?refresh=true` drop the cached snapshot and rebuild; the admin
  `POST …/{slug}/snapshot/invalidate` does the same. Use these for a change the feed never
  delivered.
- **ETag:** `apps/api/etag.py::compute_etag` is sha256 of the serialized payload with sorted
  keys — not a file fingerprint, because the payload is mutated after load (display-name
  overlay) and cold and warm paths must agree. `maybe_not_modified` answers a matching
  `If-None-Match` with 304. The frontend keeps a per-tab `Map<key, {data, etag}>`
  (`frontend/src/api/oppCache.ts`); archiving, unarchiving or deleting a run drops the
  entry, and the next normal fetch goes through the backend's change-feed path.
- The videos app uses the same `observe` pattern with its own pageToken key, so the two never
  drain each other's change feeds.

### The parent-folder blind spot and freshness overlays

The Changes feed does not reliably report a folder as modified when a child is added. Parent ids
in the feed cover any file created inside a folder a snapshot listed; what remains is a field
built from a listing the snapshot does **not** track.
`apps/opps/freshness_overlays.py` is the registry for those: on every cache hit each
`FreshnessOverlay` re-derives one field cheaply. Registered today: `runs_summary` (new run
folders under `runs/`) and `saved_overrides` (the `inputs/decision-overrides.yaml` read side).

Add an overlay only when a cached field is (1) sourced from a folder listing, (2) appended to
out-of-band mid-cache-lifetime, and (3) shown for ONE cached item per request. Never for list
views or dashboards — N cards × overlays fans out N parallel listings per page load; card-level
fields (e.g. `OppCard.run_count`) keep the cached value and heal on the next Workbench visit.
Per-phase artifact listings are deliberately not overlaid (step status comes from
`run_state.yaml` instead).

Overlay rules (the module docstring has the recipe):

- **An overlay decides cheaply whether the expensive loader must run.** `runs_summary` lists
  `runs/` once and calls the loader only when the folder-name set differs from the remembered
  set. Compare against a remembered SET, not the summary's run ids (a half-initialised run with
  no `run_state.yaml` never appears in the summary and would rebuild forever), and record the
  marker only after a successful rebuild.
- **Preserve the cached value on a falsy fetch** — never clobber a good list with an empty one
  from a Drive blip. Wrap listings in `cold_load_client`.
- **Overlays change values, not shape.** A new field is a `_KEY_VERSION` bump, not an overlay.
- **Budget tests count Drive round-trips at the client**, never calls to a mocked loader — a test
  that stubs the expensive call measures its own stub.

## Access and test patching

- **Call shared helpers by module attribute, never through a bound name.** Workspace helpers live
  in `apps/opps/access.py` and are called as `access.resolve_ace_root_folder_id(...)`
  (`from apps.opps import access`); the Drive factory is imported lazily inside each function
  (`from apps.opps.drive_client import get_drive_client`). Lookup at call time is what lets one
  `monkeypatch.setattr("apps.opps.access.X")` / `("apps.opps.drive_client.get_drive_client")`
  intercept every caller. Don't add module-level aliases or `from … import X` at import time;
  new access helpers are module-level functions. If a test seems to ignore your mock, a caller
  bound the name at import.
- Workspace-scoped endpoints resolve membership with `apps/api/deps.py::resolve_workspace_for_member`
  (non-members get 404). The public summary endpoints (`public_summary_router`) resolve the
  workspace from the URL instead.

## Drive reads hold no database connection

Each process has 8 pooled Postgres connections and a request keeps the one it used until it
ends, even after the browser has gone. So the Drive transport (`apps/opps/drive_client.py::_authorized_http`)
hands it back before every Google call (`apps/common/db.py::release_pooled_connections`). Don't call
Drive inside `transaction.atomic()`: that connection has to stay checked out.

## Drive credentials

- One shared Google service account, `ace-drive`, the same identity the `ace` CLI uses. It is
  resolved through `apps/service_accounts/registry.py::get_credentials` and bootstrapped from
  `ACE_DRIVE_SA_KEY_JSON` (`SERVICE_ACCOUNTS["BOOTSTRAP_FROM_ENV"]` in
  `config/settings/base.py`) at the full `drive` scope. No per-user Drive consent;
  `get_drive_client(workspace=…)` passes the workspace only for audit attribution.
- The SA sees only what the ACE folder's ACL grants. Removing it from that folder breaks the
  Workbench and the CLI together, with opaque 403s.
- No credential is a failure to read, like any other: see below.
- `ACE_DRIVE_ROOT_FOLDER_ID` is read only when bootstrapping a first workspace; each workspace
  stores its own `drive_root_folder_id`.

## When Drive does not answer

Everything here is read from Drive, so an unanswered read must never look like an absence. The rule
lives in `apps/opps/drive_health.py`:

- **The answer itself could not be read → `DriveUnreadable`**, mapped once in `apps/api/api.py` to a
  503 with `extras.code = "drive_unreadable"` and words a partner can act on. Never a 404 (that
  means we looked and it is not there), never an empty 200. Build the client with
  `drive_health.reading_client(workspace)`, which also covers a missing credential.
- **Part of it could not be read → serve the rest and say so**: an opp stays on the list with
  `status: "error"`, a run with `unreadable: true`, the run page with `drive_incomplete: true`, the
  public summary with `unreadable: [section, …]`.
- **Never cache an answer built while a read failed.** The snapshot and card caches have no TTL, so
  an outage's blanks would outlive the outage. Check `CachedDriveClient.read_failures`: it records
  every failed read through that client, including the ones a reader (or the vendored
  `canopy_agent_runs`) catches and logs.
- **Both cases log at ERROR**, which production reports to canopy. The ten-minute
  `sessions/continue-ended` call also reads the workspace root (`drive_health.probe`), so an outage
  is recorded when nobody has a page open.

## Writing to Drive

- **Writes go through `CachedDriveClient(..., bypass=True)`** so the same request's reads skip the
  30s TTL and the write invalidates it; a raw client leaves the next read serving a listing
  without the file just written.
- **Write the small file that confers identity first.** When a sequence has one file that makes
  the result resumable (a run's `run_state.yaml`) and a large body that doesn't, the small one goes
  first — Drive has no transactions, and ordering is the cheapest crash safety.
- **Retry a write on 429 only** (`drive_client.py::_RETRYABLE_WRITE_STATUS`): a 429 proves the
  write never ran; a 5xx may have succeeded, and retrying it duplicates. Reads retry 5xx and 429.

## Editing decisions in the Workbench

- Picking an option stages it at once: WebSocket `decision.edit` (`apps/opps/consumers.py`) →
  `apps/opps/decisions_buffer.py` (Redis, `decisions:edits:{workspace}:{slug}:{run_id}`, 24h TTL), broadcast
  to every member viewing it. The socket is `ws/w/<workspace>/opps/...`: joining needs `read`,
  each edit frame needs `decisions.write` (`docs/architecture/realtime.md` § OppConsumer).
  Nothing is durable until **Save to Drive**.
- **Save to Drive** (`apps/opps/decision_overrides.py::save_decision_overrides`) reads the buffer
  as the authoritative set (a stale tab can't clobber a concurrent edit), joins each row against
  the run's `decisions.yaml` for `phase` / `question` / `ai_default`, merges into
  `<opp>/inputs/decision-overrides.yaml` and clears the buffer. It writes to `inputs/`, not the
  run folder, because a fresh `/ace:run` reads the opp-level `inputs/` pack and never a prior
  run's `decisions.yaml`; the plugin binds overrides at its decisions write boundary.
- The public summary writes the **same file through the same functions**
  (`merge_overrides`, `make_override_row`, `write_override_rows`, `fetch_saved_overrides`).
  File rules: keep `schema_version: 1` and add optional fields only (the plugin fail-louds on any
  other version and strips unknown fields); `history` is derived on merge, never accepted from a
  writer; a revert with history is kept as a row so it stays visible; an id the run's
  `decisions.yaml` does not carry is refused, not stored.
- Row precedence in the UI: pending buffer edit > saved override > committed run override > AI
  default.
- A fork can carry edits into the new run's `decisions.yaml`
  (`opp_forker.py::_rewrite_decisions_yaml`) and clears the source buffer.
- Gate decisions (`POST …/{slug}/gates/{skill}`) are a member's approve/reject of a skill,
  recorded in `run_state.yaml`'s `gates:`.

## Simulations

A simulation is a programme played forward over a stated period and frozen at points in time
(steps/frames), each showing every surface as it looked then. ACE authors it in Drive under
`<opp>/simulations/<sim-id>/` (layout and schema in `apps/opps/simulations.py`'s docstring);
`POST …/simulations/{id}/sync` copies it into Postgres + object storage
(`apps/opps/simulation_store.py`), after which views never read Drive; an unsynced simulation
still reads from Drive. API: `apps/opps/simulations_api.py` (members only). UI:
`/ace/w/<ws>/opps/<opp>/simulations/<id>?frame=&panel=`.

- **Honesty:** the reader never invents a value — absent v2 fields are null and shown as "not
  recorded"; an unlabelled panel is reported as `unlabelled`, never defaulted to real; a missing
  image stays missing. Simulated time is labelled as such ("Day 16"), never as a real date. The
  only frozen snapshot kind is a Labs workflow saved run (`workflow_run`); anything else reads as
  no snapshot.
- **File serving is scoped:** `simulations.file_bytes` resolves only ids found while listing the
  simulation's own folder — the listing is the authorization boundary.
- **Read-only share link:** off by default; a `content.write` member creates it
  (`POST/DELETE …/simulations/{id}/share`, synced simulations only, else 409). The public payload
  (`GET /api/opps/public/simulations/{token}`, `noindex`, 60s cache dropped on turn-off) rewrites
  every capture to the token's own asset route and carries no Drive ids, proxy URLs or
  member-only fields. Unknown, malformed and turned-off tokens 404 identically.

## Library program link

An opp can link to a program in the PovGrad content library (`OppWorkspace.library_program_*`,
`GET/PUT …/{slug}/library-program`, `apps/opps/library_build.py`, `library_run.py`). The design
lives in the ACE repo (its povgrad-library-app-and-ace-web-embed spec), not here.

## System overview (`apps/system`)

`apps/system/` describes the vendored ACE plugin: `reader.py` loads agents, skills, the artifact
manifest and `skills/_qa-decisions.md`; `parsers.py` holds the pure parsers (frontmatter,
manifest, `parse_qa_decisions`); `version.py` compares the local plugin `VERSION` with the latest
published one (cached); `api.py` serves `/api/system/…`. The surface is Dimagi-only
(`api.py::_require_internal`) except `/version` and `/skill-products`, which every Workbench
member — outside reviewers included — reads. `POST …/refresh-plugin` refreshes the vendored plugin
to latest main without an image rebuild.
