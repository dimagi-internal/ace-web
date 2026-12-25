# CLAUDE.md — ace-web

ace-web is the web harness for ACE (AI Connect Engine): the **opp Workbench** that shows
every ACE run (read from Google Drive), plus the partner-facing **public run summary**, the
**videos** app and **transcript ingest**. It runs no Claude itself. Programmatic runs
execute on canopy's cloud runner, and interactive chat is canopy-hosted chat embedded in
the SPA. Django + Channels + Django Ninja backend, React SPA, AWS ECS behind the shared
connect-labs ALB at `/ace/`.

> **How to write this file.** Current state only. Each rule is ≤ 2 lines plus a pointer
> to where it is enforced or detailed. Detail goes in `docs/architecture/<topic>.md` (or
> `docs/deploy.md`). History (what changed, when, why, which PR) goes in the PR
> description, not here or in a topic doc. Size (≤ 60,000 chars) and history (no ISO
> dates, no PR numbers) are checked by `tests/test_claude_md_guard.py`.

## Read before touching X

- sign-in, second factor, PATs, admin access, outbound mail → `docs/architecture/auth.md`
- workspaces, roles, invites, membership, per-opp tenancy → `docs/architecture/workspaces.md`
- apps/opps Workbench, Drive reads, the opp cache, decision editing, simulations → `docs/architecture/opp-workbench.md`
- forks, clones, archive, replay, products/flow, previews, viewers, run compare, lineage → `docs/architecture/opp-runs-replay.md`
- the public run summary and its write endpoints → `docs/architecture/public-summary.md`
- canopy chat, host grant, live probe, site.json, page state, runs on canopy → `docs/architecture/canopy.md`
- WebSockets, presence, Channels/Redis, the `/ace/ws/` prefix → `docs/architecture/realtime.md`
- MCP tools, `x-mcp-expose` → `docs/architecture/mcp-surface.md`
- videos, beat editor, templates, media library → `docs/architecture/videos.md`
- transcript ingest, cost/timing, structure view → `docs/architecture/ingest.md`
- the React frontend, generated types, canopy npm packages → `docs/architecture/frontend.md`
- the Workspace Activity view → `docs/architecture/workspace-activity.md`
- UI analytics (Umami page views/events, privacy rules, redirect routes need `handle: REDIRECT`), product areas (`.canopy/product-areas.yaml`) and the weekly area-usage report → `docs/architecture/analytics.md`
- deploy, infra, local dev, observability, merging → `docs/deploy.md`
- post-deploy UI probe → `docs/qa/e2e-probe.md`; scripted walkthroughs → `docs/walkthroughs/README.md`

Topic docs are long; grep them for the section you need rather than reading whole.

## Layout

```
apps/
  activity/          Workspace Activity aggregator + timeline feed
  analytics/         request recorder + weekly per-product-area usage (`/api/analytics/area-usage`)
  api/               Ninja API root, OpenAPI/Scalar/Redoc, FastMCP bridge at /api/mcp/
  auth/              User model; password (allauth + MFA), Google OIDC, Connect OAuth; identity.py
  canopy/            canopy host site: act_as, host grant, probe, run_dispatch (runs → canopy turns)
  common/            CLI backend helpers, Channels auth, problem+json
  ingest/            JSONL transcript upload, cost/timing + structure aggregators, pricing
  mobile/            migration stub only — ace-web has no mobile/emulator code
  opps/              opp Workbench (Drive-backed), public summary, snapshot cache, forks/clones
  presence/          cross-app viewer presence (ws/presence/, Redis HASH store)
  service_accounts/  personal access tokens, service-account registry
  sessions/          Session/Message engine for programmatic runs (seeded_run, resume) — NOT chat
  system/            System Overview tab; reads the vendored ACE plugin's metadata
  videos/            video program editor (Drive-backed) + render orchestration
  workspaces/        multi-tenant workspaces, roles, invites, membership audit
config/              split settings (base, development, production, e2e, test, …), asgi
frontend/src/        React SPA (api/, canopy/, components/, pages/, presence/, …)
e2e/                 Playwright suite (separate bun workspace)
video-production/    connect-videos — the Remotion renderer the videos app shells out to
scripts/qa/          labs_probe.py — post-deploy probe of every UI surface
deploy/aws/          ace-web.cfn.yaml (task def + service), one-time setup
```

Stack: Django 6.1, Channels 4, Django Ninja + Pydantic v2 (uvicorn ASGI); React 19, Vite 5,
TypeScript 5, Tailwind 4, bun; PostgreSQL (shared labs RDS, database `ace_web`); Redis for the
channel layer, presence and caches. Versions: `pyproject.toml`, `frontend/package.json`.

## Develop, test, ship

- **Python env (once per worktree, before any pytest/ruff):** `uv venv --python=3.13 .venv && uv pip install --python .venv/bin/python -e ".[dev]"`. A bare `pytest`/`ruff` resolves to a global interpreter and fails with confusing import errors.
- **Local stack:** `docker compose up` → `http://localhost:8001/ace/` (Postgres 5434, Redis 6380). Details: `docs/deploy.md`.
- **Tests:** `.venv/bin/pytest` (in-memory SQLite, no Postgres). Frontend: `bun run test` and `bunx tsc -b` from `frontend/`.
- **Writing a test:** the expected answer comes from what was asked, not from today's output; check the value, not that something exists; test the refusal and the exact limit; fake only what is outside this repo; add your case to the test already there. For access, secrets or data loss, prove it with `canopy test-audit mutate`. Method: `testing-a-change` and `improving-a-test-suite` in `connect/programmer` (`project_skill`); standard: canopy's `agent-core/testing.md`.
- **Lint/types:** `.venv/bin/ruff check .`; `basedpyright`.
- **Required checks** (`main protection`, strict — the branch must be up to date): `pytest + ruff`, `schemathesis contract tests`, `basedpyright`. Frontend and e2e jobs are NOT required, so run `bun run test` + `bunx tsc -b` yourself before merging a frontend change. Strict up-to-date is what makes squash-merge safe; don't relax it.
- **API change → commit regenerated types:** dump `frontend/openapi.json` and regenerate `frontend/src/api/generated.ts`; `regen-openapi.yml` only verifies (commands in that workflow). This includes docstrings on Ninja views/schemas — they are OpenAPI descriptions.
- **Deploy:** Actions → `deploy-ace-web-labs.yml`, from `main` only; set `run_migrations: true` on schema changes. CloudFormation (`deploy/aws/ace-web.cfn.yaml`) is the only writer of the running config — never roll back with `ecs update-service --task-definition`. Runbook: `docs/deploy.md`.
- **After a deploy:** run `scripts/qa/labs_probe.py` (`docs/qa/e2e-probe.md`).

## Cross-cutting rules

**Public repo**
- This repository is PUBLIC. No customer, partner or person names, PII or secrets in commits, PR titles or bodies (GitHub keeps PR edit history), code comments, or test fixtures — use `example.org` addresses and generic names. Describe a security fix by its bug class, never with a working exploit.

**Runs and canopy**
- ace-web runs no Claude. Every run goes through `apps/canopy/run_dispatch.py::start_turn` (a session-targeted canopy turn); monkeypatch that in tests. `docs/architecture/canopy.md`.
- A turn a person causes runs as THAT person (`actor=`) in a canopy session they own, never the owner's session; a run with no resolvable identity is refused — there is no fallback identity.
- Server-side canopy calls act as the person (`apps/canopy/client.py::act_as`); the SPA uses the short-lived token, never the signing key. ace-web's `sub` is the lower-cased email; `config/canopy_host.py` must stay derived from settings, not a static dict.
- `origin_key` is stamped server-side from the membership-checked path, never from the request body (`apps/canopy/api.py`).
- Host-grant scopes come only from `apps/canopy/grant.py` (`PAGE_SCOPES` / `SCOPE_TOOLS`); delegated MCP calls are GET-only. Renaming an `x-mcp-expose` view renames an MCP tool other code names.
- Calling a new canopy endpoint means adding it to `CONSUMED` in `frontend/scripts/gen-canopy-contract.mjs` and regenerating; never hand-cast canopy responses.
- `apps/sessions` is live run infrastructure (`Session`/`Message`/`IngestUpload` back `seeded_run`, resume, ingest, activity), not a deletable chat app.

**Auth and access**
- Three sign-in doors (password + mandatory second factor via allauth, Google, Connect) all end in `apps/auth/identity.py` (`admit` → `resolve_user` → `start_session`). Never reimplement admission, linking or session start in a view; `apps/auth/tests/test_admission_parity.py` runs every rule through all three.
- Never hand-roll TOTP, recovery codes, reset tokens or pending-login state — allauth owns them (`apps/auth/allauth_adapter.py`, `apps/auth/mfa_enforcement.py`).
- Sign-in admission is `apps/auth/login_gate.py::admission_rule` (allowed domain, pending invite, or existing membership). Allowlisted-domain addresses sign in with Google only. No open signup; workspace access comes only from an invite or explicit membership.
- Never move the Google or Connect callback URLs — they are registered externally. Login settings are URL names so redirects keep the `/ace` prefix; a bare `/` on the shared host lands in another app.
- Decide access by capability, never by role name: `apps/workspaces/permissions.py::MINIMUM_ROLE` via `perms.can` / `apps/api/deps.py::resolve_workspace_for`. `tests/test_roles_named_only_in_workspaces.py` fails on role names outside `apps/workspaces/`.
- Non-members get 404, not 403, so existence isn't leaked. Every authorization check covers the resource, not just "signed in" — WebSocket consumers included (`docs/architecture/realtime.md`).
- Every membership change goes through `apps/workspaces/audit.py::record_membership_change`; every tenancy change writes a `TenancyChange` (`apps/opps/tenancy.py`) — same transaction.
- A token cannot mint a token: a bearer request or a `pat-to-session` cookie (`mfa_enforcement.acts_by_token`) is refused at `POST /api/tokens`, `/auth/cli/authorize/` and the admin. Check `acts_by_token` on any new credential-minting or admin path.
- Session cookies are tenant-unique and path-scoped (`sessionid_ace`, `csrftoken_ace` on `/ace/`) because the host is shared with other labs apps.

**Opps, Drive and caching**
- Drive is the source of truth for opps, runs, steps, artifacts and video specs — no ORM tables for them (`apps/opps/models.py` keeps thin wrapper rows only). A pre-run opp folder (no runs yet) is a valid state; don't tighten the loader to require a run.
- Read step status from `run_state.yaml` content, not artifact presence; a fork writes `run_state.yaml` before its bulk copy. `docs/architecture/opp-runs-replay.md`.
- Bump `apps/opps/snapshot_cache.py::_KEY_VERSION` in the same commit as any cached snapshot shape change. Never add a TTL to the snapshot cache; never scope the Drive changes feed with `driveId=` (`apps/opps/drive_changes.py`). Listing-derived cached fields need a freshness overlay (`apps/opps/freshness_overlays.py`).
- Read `*.md` prose from Drive via `apps/opps/drive_export.py::read_prose`; the markdown export is name-gated and never applied to YAML (ACE writes everything as Google Docs).
- Every Drive `q` string interpolates values only through `apps/opps/drive_client.py::q_literal`; a stored folder id must match `[A-Za-z0-9_-]+` (`apps/workspaces/api.py::_parse_folder_id`).
- Retry Drive writes on 429 only — a 5xx may have written and a retry duplicates (`apps/opps/drive_client.py`).
- In tests, patch the function on its home module (`apps/opps/access.py`, `apps/opps/drive_client.py::get_drive_client`), not a per-view import.
- Opps list, snapshot and runs return `response={200: dict}` deliberately; run `scripts/qa/labs_probe.py` before tightening them to Pydantic schemas.
- The public run summary payload is a frozen external contract (`apps/opps/tests/test_public_surface_contract.py`); add fields only. Anyone may read it; writes are signed-in members with `decisions.write` only. Key presentation off `viewer.plain`, writes off `viewer.can_write`, never off `is_member`. `docs/architecture/public-summary.md`.
- Open asks are a filter of the run's own `decisions.yaml`, never a second store (`apps/opps/tests/test_no_legacy_ask_ledger.py`). Superseded decision rows are history, never live choices.

**Product areas**
- `.canopy/product-areas.yaml` names ace-web's product areas; a new API route or SPA page must be claimed by an area's `routes` (`apps/analytics/tests/test_product_areas_manifest.py` fails otherwise). Never rename or reuse an area key.
- ace-web sends its manifest and weekly usage to canopy itself, signed with its host-site key (`apps/analytics/canopy_report.py`); never give an agent a staff token to pull them. Log a failed send by code and status only.
- Anything logged at ERROR, and any unhandled exception, is counted and reported to canopy by class and place only (`apps/analytics/error_reports.py`); log an expected refusal below ERROR.
- The area-usage report is counts only: no ids, emails, slugs, paths or messages (`apps/analytics/tests/test_area_usage.py`). `docs/architecture/analytics.md`.

**Runtime**
- Deploys overlap two ECS tasks (one runs otherwise): in-process state must be safe across tasks (Redis channel layer, never `InMemoryChannelLayer` outside tests). WebSocket routes carry no `/ace` prefix; the nginx proxy strips it.
- Validate video slugs and run ids with `apps/videos/service.py::is_valid_slug` before any subprocess.
- The ACE plugin is vendored at `/app/vendor/ace` and refreshed from ACE `main` at container start (`scripts/refresh-ace-plugin.sh`; kill-switch `ACE_PLUGIN_AUTO_UPDATE=false`). It is read, never run. `docs/deploy.md`.
- Errors are RFC 7807 `application/problem+json`; success responses are bare typed payloads. `/api/health` is public.
- Android emulators are canopy capability leases the agent claims itself; ace-web carries no mobile code.
