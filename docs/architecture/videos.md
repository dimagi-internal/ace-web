# Videos — programs, beat editor, templates, media library

`apps/videos/` is the workspace-scoped video program editor: specs live in
Drive, renders shell out to the Remotion toolchain bundled at
`video-production/connect-videos/`, and the React beat editor edits a run's
`spec.yaml`. Start at `apps/videos/api.py` (router, mounted at
`/api/w/<ws>/videos/`), `apps/videos/service.py` (spec I/O, edit ops, render
chain) and `frontend/src/components/videos/BeatEditor.tsx`.

## Storage: Drive is the source of truth

Layout under each workspace's Drive root (`apps/videos/drive.py`):

```
videos/
├── <program-slug>/runs/run-NNN/spec.yaml   (+ output.mp4, explorer.tar.gz, feedback.md)
├── library/video/<subfolder>/<file>.mp4 + <file>.json   human-curated clips
├── library/audio/<hash>.mp3 + <hash>.json               machine-written TTS clips
├── shared/                                              music bed, brand assets
├── _templates/<template-id>/                            template kits (below)
└── existing_content/                                    legacy assets, still read as a fallback
```

- `list_program_slugs` skips the infrastructure folders
  (`drive.py::_NON_PROGRAM_FOLDERS`) and anything starting with `_`.
- Local disk at `ACE_VIDEOS_ROOT` (default: the bundled
  `video-production/connect-videos/`) is **render scratch only**. A render
  stages the spec from Drive to local first (`service.py::_stage_spec`).
- **Ownership:** a program's `spec.yaml` declares `workspace: <slug>`;
  `api.py::_require_program` / `_require_run` 404 a program whose declared
  workspace is not the URL's. Reads need membership
  (`resolve_workspace_for_member`); writes (create, copy run, edit, build,
  template save) need content-write (`resolve_workspace_for(…, CONTENT_WRITE)`).
- **Slug and run-id validation (`service.py::is_valid_slug`, `is_valid_run_id`)
  is mandatory before any subprocess spawn** — the render chain is a shell
  string with the slug interpolated. `serve_media` additionally rejects any
  `file_name` that is not a bare basename.
- Spec YAML is round-tripped with ruamel (`service.py::_yaml`) so comments and
  key order survive edits.

### Caches

- `apps/videos/cache.py` — Django-cache (Redis) wrappers under one `videos:`
  namespace: program slugs, run ids per program, spec text per run. 60s TTL as
  a fallback for out-of-band Drive edits; API writes update the cache directly.
- `apps/videos/drive_changes.py::observe` — the Drive Changes API observer, a
  mirror of `apps/opps/drive_changes.py` with **its own pageToken key**. Opps
  and videos must not share a token: the first consumer would drain the change
  feed and the other would never see its changes. A 410 (expired token)
  re-seeds and clears the workspace's file cache.
- `apps/videos/file_cache.py` — reverse index Drive `file_id` →
  `(slug, run_id, kind)` for files cached on local disk (`output_mp4`,
  `explorer_archive`). When `observe` reports a file changed,
  `file_cache.invalidate` unlinks the local copy and the next request
  lazy-pulls fresh bytes. `publish_render_artifacts` records the mapping on the
  rendering host too, so a republish elsewhere still invalidates it.

## Rendering

- `service.py::trigger_rerender` stages spec + shared assets + manifest clips,
  then spawns `npm run hydrate` (optional) → `npm run render` →
  `npm run build-clip-explorer` → `manage.py videos_publish_artifacts` in the
  background (`cwd=ACE_VIDEOS_ROOT`, output to `runs/<run>/render.log`).
  `trigger_build_only` rebuilds just the explorer.
- **Library refs are rewritten before the renderer sees the spec**
  (`service.py::_rewrite_library_refs_in_spec`): `library:…` manifest values
  become `gdrive:<id>.<ext>` on the local staged copy only; the Drive spec keeps
  the stable `library:` form. Unresolvable refs are left as-is and surface as
  missing assets.
- **One render per run at a time**: a Redis busy key (1h TTL) guards it, and it
  is *not* cleared on success. `service.py::render_status` therefore derives
  done/failed: done when `explorer/index.html` is newer than the start stamp;
  "appears failed" after `_RENDER_FAILURE_AFTER_SECONDS` with no sentinel.
- On success, `publish_render_artifacts` uploads `output.mp4`,
  `explorer.tar.gz` and `feedback.md` to the run's Drive folder, then
  best-effort publishes newly synthesized audio to the audio library.
- **Labs does not render voiced videos**: the task has no `ELEVENLABS_API_KEY`
  (`deploy/aws/ace-web.cfn.yaml`), so `render.ts` exits before Chromium starts.
  The task is not sized for Chromium either: raise its memory in that file
  before enabling renders there. Voiced renders run on a workstation via
  `scripts/render_locally.py --publish` (host Node/Chromium; Drive staging and
  publishing through the Django container). Inside Docker on macOS the in-app
  Re-render fails because the bind-mounted macOS `node_modules` cannot run in
  Linux — use the script.
- The backend image bundles the toolchain (Dockerfile: ffmpeg, Node,
  `npm install` in `video-production/connect-videos`), so a change under
  `video-production/**` needs an image rebuild to take effect
  (`.github/workflows/build-backend.yml` triggers on it).
  `.github/workflows/videos.yml` gates the toolchain itself (tsc + vitest +
  Remotion bundle).
- `scripts/qa_render.py` is a deterministic smoke check of a rendered MP4
  (silent audio track, canvas overflow, leaked test sentinels, broken
  stream).

## Serving media — `api.py::serve_media`

- Honours `Range` requests so the scrubber works before the file is buffered;
  MP4s are written with faststart by the renderer.
- Polls `drive_changes.observe` first, then serves from disk, with three
  recovery paths before a 404: a dangling clip symlink (the explorer build
  symlinks `@alias.mp4` into the host's hydrate cache
  `~/.cache/connect-videos/<gdriveId>.<ext>`, which the container cannot follow
  — the gdrive id is parsed out and fetched through the workspace service
  account into `<videos_root>/assets/clip-cache/`); a clip missing entirely
  (resolved via the run's manifest); and `final.mp4` published from another
  host (lazy-pulled from Drive, explorer symlink recreated). This is what lets
  a fresh ECS task or a sibling task serve a render it did not produce.
- The library has its own Range-aware streams (`stream_library_video`,
  `stream_library_audio`).

## Beat editor (React)

`frontend/src/components/videos/` — `BeatEditor` + `editorReducer` +
`applyOps` + drawer (`drawer/EditDrawer.tsx`, swappable `DrawerShell` /
`ModalShell`). Rendered by `frontend/src/pages/VideoExplorerPage.tsx` whenever
the run detail carries a parsed `run.spec`; the legacy clip-explorer iframe is
the fallback for runs without one.

- **Local buffer, batched save.** Edits are ops in a buffer;
  `effectiveSpec = applyOps(spec, buffer)` drives every read-side component.
  The reducer **coalesces by target** (`types.ts::opCoalesceKey`): only the
  last op per key survives — add/remove of the same beat share
  `beat-presence:<id>`, every reorder rewrites the one `set-beat-order` slot.
- **Save = `POST …/runs/{run}/edit-batch`** (`service.py::apply_edit_batch`):
  one Drive read + one write, **all-or-nothing** (any failing op → 400, nothing
  saved), empty batch does no Drive I/O. Saving never re-renders; rendering is
  `POST …/build`.
- **Adding an edit op touches five places in step**:
  `frontend/src/components/videos/types.ts` (`PendingChange` and
  `opCoalesceKey`), `frontend/src/components/videos/applyOps.ts`,
  the op `Literal` in `apps/videos/schemas.py`, and
  `apps/videos/service.py::_apply_single_op` (which mirrors the renderer's
  `video-production/connect-videos/scripts/explore.ts` edit semantics).
- `set-stat` targets `problem` or `impact[N]`; absent fields are no-ops and an
  explicit `null` `source` deletes it (tri-state).
- The trim widget uses window-level pointer listeners plus keyboard nudge
  (`drawer/TrimBar.tsx`).

**Looks like a bug, isn't:**

- The rendered video opens on a black frame (the intro animation starts there),
  and the tagline overlaid on the paused player is part of the rendered video,
  not UI. Both are visible because the paused player shows a play overlay.
- The narration drawer finds the cached TTS clip by recomputing the renderer's
  key, `sha256("voiceId::model::script")[:16]`
  (`video-production/connect-videos/src/lib/voiceover.ts`,
  `drawer/panels/NarrationPanel.tsx`). Changing `voice_id` or `model` in the
  spec invalidates existing audio.

## Video-spec templates — `apps/videos/templates.py`

Gallery `videos/templates`, editor `videos/templates/:id`
(`frontend/src/pages/TemplateEditorPage.tsx`, panels under
`frontend/src/components/videos/template/`), batched save via
`PATCH /api/w/<ws>/videos/templates/<id>`.

- A template is a **3-file kit** in Drive at `videos/_templates/<id>/`:
  `meta.yaml`, `prompt.md`, `example.spec.yaml`. The repo seed names differ
  (`template.yaml`, `generate.prompt.md`) — see `templates.py::_FILE_MAP`.
- **`example.spec.yaml` is the single source of truth for the spec's shape**:
  the BeatEditor edits it and the generation agent adapts it for a new program
  (`NewProgramDialog` and the generate prompts start from it). Don't add a
  separate blank skeleton with placeholders — it duplicates the example and
  drifts; an agent adapts a complete example more reliably than it fills a
  form.
- Every save goes through `service.py::validate_spec_structure`, so a saved
  example always renders; saving clears the template cache.
- **Drive is the runtime source; the repo tree is only the seed**
  (`video-production/connect-videos/templates/`, also the connect-videos test
  fixtures). `seed_templates` fills in missing files one at a time and never
  overwrites, so editing a repo template does **not** reach an already-seeded
  workspace — edit it in the template editor. Seeding happens lazily on the
  first `list_templates` against an empty Drive folder, or explicitly via
  `manage.py videos_seed_templates`.
- New programs: an agent following a template's prompt POSTs a complete
  `spec_yaml` to `POST …/videos/programs`; the server validates structure, slug
  uniqueness and that the spec's `workspace:` matches the URL, and writes
  `run-001`.

## Media library — `apps/videos/library/`

Page `videos/library` (`frontend/src/pages/MediaLibraryPage.tsx`).

- **Drive holds the media + per-file JSON sidecars; Postgres holds a fast
  index** (`VideoLibraryEntry`, `AudioLibraryEntry` in `apps/videos/models.py`).
  The reader (`library/reader.py`) and ref resolver (`library/refs.py`) only
  query the DB; Drive is walked at sync time (`library/sync.py`:
  `import` = Drive → DB, removing rows whose files are gone; `export` = DB →
  sidecars, skipping byte-identical writes). Run it with
  `manage.py videos_sync_library --workspace=<slug>` locally, or the
  `sync-video-library-labs.yml` workflow on labs, when content lands in Drive
  out of band or the tables are empty.
- Per-file sidecars (`foo.mp4` ↔ `foo.json`), never a per-folder index: audio
  is written one clip at a time during renders, and a shared index would race.
  Folder name = category.
- Sidecar schemas are **strict** (`library/sidecar.py`, `extra="forbid"`):
  video sidecars are hand-written (`name`, `tags`, optional `description`);
  audio sidecars are machine-written at synthesis by
  `connect-videos/src/lib/voiceover.ts::synthesize` (`voice_id`, `model`,
  `text`, `duration_sec`, `generated_at`, and optional `alignment` — the
  ElevenLabs per-character timings `characters` /
  `character_start_times_seconds` / `character_end_times_seconds`, or `null`).
  A field the renderer adds to its sidecar must be added to `AudioSidecar` too,
  or sync marks those clips `malformed-sidecar`. The DB row doesn't store
  `alignment`; audio `export` carries it over from the existing Drive sidecar,
  because the renderer only reuses a cached clip whose sidecar has one.
- Spec reference syntax: `library:video/<subfolder>/<filename>` or
  `library:audio/<filename>` (audio is keyed on the bare hash). Audio is
  otherwise implicit — narration text + `voice` config produce library entries
  on synthesis.
- Tag conventions are advisory, not enforced: topic/identity tags (country,
  programme area) and role tags (`field-footage`, `app-screenshot`, `b-roll`,
  `drone`, …). Generators prefer a `library:` ref over a raw `gdrive:` id.
- `existing_content/` is still read as a fallback
  (`service.py::stage_existing_content_locally`).

## Snippets

`apps/videos/snippets.py::ingest_manifest` upserts `VideoSnippet` rows (labeled
ranges into one master clip) from a canopy snippet manifest, idempotent on
`(workspace, snippet_key)`; driven by `manage.py videos_ingest_snippets`.

## MCP exposure

Read endpoints (programs, runs, render status/log, feedback, library lists,
templates, snippets) carry `openapi_extra={"x-mcp-expose": True}` and so appear
as tools on ace-web's MCP bridge (`apps/api/mcp_server.py`). Writes are not
exposed.

## Tests and probes

- Backend: `apps/videos/tests/`, `apps/videos/library/tests/`.
- `scripts/qa/beat_editor_e2e.py` walks the beat editor against a deployed or
  local ace-web (seed program → open drawers → edit → Save → verify YAML);
  `scripts/qa/beat_editor_screenshots.py` captures it.
