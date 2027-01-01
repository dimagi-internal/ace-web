# ace-web and canopy

ace-web is a canopy **host site**: interactive chat, page state and ACE run
execution all live in canopy-web, and ace-web's job is to vouch for the person
using it and to act *as that person* in canopy. Start in
`apps/canopy/client.py` (identity + outbound calls), `apps/canopy/api.py` (the
REST surface the SPA uses), `apps/canopy/grant.py` (canopy calling us back) and
`apps/canopy/run_dispatch.py` (runs). The browser side is `frontend/src/canopy/`.

## Identity: ace-web acts as the person, never as itself

- **Signing, not a shared secret.** ace-web holds a private key
  (`CANOPY_SIGNING_KEY`, RSA-4096 signing PS256; the code also accepts an
  Ed25519 / P-256 key). ace-web accepts only PS256 from canopy
  (`CANOPY_ACCEPTED_JWS_ALGORITHMS` in `deploy/aws/ace-web.cfn.yaml`). canopy holds only the public half on its `ace-web` host-site
  row, so nothing in canopy's database can impersonate anyone. The key lives in
  AWS Secrets Manager (`ace-web/canopy-signing-key`, wired as `ValueFrom` in
  `deploy/aws/ace-web.cfn.yaml`); `manage.py canopy_signing_key` makes one and
  `docs/deploy.md` § "Rotating the canopy signing key" is the rotation order.
- **The assertion.** `client._assertion` / `client.arrival` sign a 60-second,
  single-use visitor assertion (`iss` = `CANOPY_APP_NAME`, `sub` = the person,
  `aud` = canopy, `kid` = RFC 7638 thumbprint) through the canopy SDK
  (`canopy_sdk.host`, package `dimagi-canopy`, pinned to a release wheel in
  `pyproject.toml`). `client.visitor_token` trades it at canopy's contact-token
  endpoint for a short-lived token. The arrival always carries `agent_slug`
  (`CANOPY_AGENT_SLUG`), which names the canopy tenant — without it canopy
  refuses once a second workspace registers a site called `ace-web`.
- **`sub` is the lower-cased email** (`grant.subject_for`), not `user.pk` (the
  SDK default). Don't change it: every contact canopy has stored is keyed on it,
  and the grant, probe and delegated auth all look people up by email.
- **Who the person is, is canopy's answer.** An existing canopy user at one of
  the site's `resolvable_domains` arrives as themselves (`kind: "user"`);
  anyone else arrives as a **contact** (`kind: "contact"`) — a first-class
  principal on canopy's `/api/contact/…` surface, never a degraded user and
  never a newly created account. `client.act_as(email)` returns a
  `client.Principal` that routes every later call (create, send, stop, turn
  reads, transcripts) to the right surface; nothing else in ace-web branches
  on the kind.
- **There is no fallback identity.** A run whose owner has no email is refused
  (`run_dispatch.DispatchError`), because a run attributed to someone else lies
  about who asked.
- **The key is published, not pasted.** `GET /api/canopy/jwks`
  (`apps/canopy/api.py::jwks`, `auth=None` on purpose — it is a public key)
  serves the live key plus retired public halves from
  `CANOPY_RETIRED_PUBLIC_KEYS` (`client.published_jwks`; unset outside a
  rotation — `docs/deploy.md` § Rotating the canopy signing key). Keep a retired key
  published through the rollover window: dropping it refuses every assertion
  already in flight. A malformed retired key is skipped, never allowed to hide
  the live one (`config/canopy_host.py::_retired_keys`).
- **`CANOPY_HOST` is derived, not stored.** `config/canopy_host.py::CanopyHostSettings`
  computes the SDK's settings from the flat `CANOPY_*` settings on every read,
  so `override_settings(CANOPY_SIGNING_KEY=…)` in a test still reaches the SDK.
  Don't turn it into a static dict. The scope/page registries it exposes are
  code (`apps/canopy/grant.py`), not environment.

## Hosted chat: the browser talks to canopy directly

Chat is canopy-hosted, not a flag. Session state, messages, drafts, presence in
chat and turn execution all live in canopy-web; the SPA uses the shared
`canopy-ui` chat kit (`frontend/src/canopy/CanopyChatPanel.tsx`).

- **Where the browser calls.** `GET /api/canopy/status` returns
  `CANOPY_PUBLIC_BASE_URL`: canopy's own address in prod (cross-origin; canopy
  answers ace-web's origin with CORS and the call carries only the Bearer token
  this page minted — no cookies), or the `/canopy` vite proxy path in dev
  (`frontend/vite.config.ts`, which strips the prefix for both HTTP and the
  chat WebSocket).
- **Token mint.** `POST /api/canopy/token?page=<spa path>`
  (`apps/canopy/api.py::token`) returns `token`, `expires_at`, `kind`. Fields
  are picked explicitly rather than passing canopy's dict through a strict
  schema, so a field canopy adds never 500s our mint. The SPA uses the token as
  `Authorization: Bearer` on canopy REST (cache: `frontend/src/canopy/token.ts`).
- **Chat WebSocket: a one-time ticket per connection.**
  `frontend/src/canopy/ws.ts::fetchCanopyWsUrl` trades the token over REST
  (`/api/embed/ws-ticket` for a user, `/api/contact/ws-ticket` for a contact)
  for a ticket good for one socket for 30 seconds, and puts the ticket — not the
  token — on the URL, because URLs land in access logs. Call it for every
  connection, reconnects included. `buildCanopyWsUrl` (token on the URL) exists
  only for callers that cannot await.
- **Session create is ours, and workspace-scoped.**
  `POST /api/w/{workspace_slug}/canopy/sessions` (`apps/canopy/api.py::sessions`)
  requires `content.write` in that workspace (404 to a non-member, no existence
  leak), adds opp linkage (`opp_slug` / `opp_run_id` / `opp_step_skill`), and
  stamps `metadata.origin_key = "ace-web:<workspace_slug>"` **from the
  membership-checked path parameter, never from the request body**. Every ace
  workspace maps to one canopy workspace (`CANOPY_WORKSPACE`), so `origin_key`
  is what scopes canopy's session LIST (`?origin_key=`) to one ace workspace;
  if a caller could set it, one workspace's member could list another's chats.
  Browser side: `api.ts::createCanopySession`, `client.ts::aceOriginKey`.
- **By-id reads are closed upstream.** canopy applies one visibility predicate
  to its list and to `GET /api/canopy-sessions/{id}` (creator, participant, or a
  bound runner-discovered session), so a co-tenant holding a session UUID cannot
  read the chat. Don't build per-workspace canopy tenancy for isolation;
  `origin_key` is still required for list scoping.
- **Never a dead page.** `frontend/src/canopy/useCanopyStatus.ts` gates every
  chat surface (chat pages, `RecentSessionsSidebar`, `StepChatPane`) and
  degrades to a visible "chat is unreachable" message; every user-triggered
  canopy call surfaces its error rather than swallowing it.
- **Routes** (`frontend/src/router.tsx`, under `/w/:ws/`): `chat` and
  `chat/c/:canopyId` are canopy chat; `chat/:slug` redirects to chat home;
  `chat/:slug/structure` is a live, different route (an ace-web `Session`'s
  structure/cost breakdown).

### Ops prerequisites (each fails in a way that is hard to diagnose)

1. canopy's `ace-web` host site carries our **public** key (or our JWKS URL),
   the `connect` workspace, `resolvable_domains` covering
   `ACE_ALLOWED_EMAIL_DOMAINS`, and agent `ace`. Without `CANOPY_SIGNING_KEY`
   set, `GET /api/canopy/status` reports `enabled: false` and chat is
   unreachable (`api._enabled`).
2. A canopy `Agent` whose slug is `CANOPY_AGENT_SLUG` (default `ace`) exists in
   the workspace named by `CANOPY_WORKSPACE` — session create 404s otherwise.
3. `aud` matches: we sign `CANOPY_BASE_URL` (override with
   `CANOPY_ASSERTION_AUDIENCE`) and canopy verifies against its own public URL,
   so a canopy address change breaks every assertion in flight.
4. A domain outside the site's `resolvable_domains` is not an error — those
   people arrive as contacts, a narrower ACL.

## Page state: telling the agent what is on screen

A canopy session's `metadata` is stamped once at create and then frozen, so it
cannot say which step or run the reader is looking at now. canopy's page
contract carries that instead: `PUT /api/canopy-sessions/{id}/page-state` holds
a live declaration the agent re-reads through its own `current_page` MCP tool
(a copy is folded into the first message so turn one does not race the MCP
connection).

ace-web's half is `frontend/src/canopy/usePageState.ts::useCanopyPageState` +
`api.ts::declareCanopyPageState`, wired into `StepChatPane`. It is plain REST on
the session with the token ace-web already mints — no iframe, no widget, no
change to `CanopyChatPanel`. Rules it must keep:

- **Declare the selection, never the rows**: ids + `backing_tool` (the MCP tool
  that resolves them). canopy refuses a declaration over 8 KiB (`too_large`,
  surfaced as `CanopyPageStateRejected`) to enforce this; rows would duplicate
  our API, go stale, and add a second place to get access control wrong.
- **`backing_tool` must name a real MCP tool** — `apps_opps_api_get_step`, the
  operationId FastMCP derives from `GET /api/w/{ws}/opps/{slug}/steps/{skill}`.
  A name that resolves to nothing is worse than none: the agent will try it.
- **A failed declaration is non-fatal** (warn and carry on; the agent knows
  less, the chat still works).
- **Only one PUT in flight**, newest state held until it drains, intermediate
  states dropped. canopy replaces wholesale, so a slow PUT for the previous
  step landing last would restore the staleness this exists to remove.
  Comparison is on the serialised value, not object identity.

**`page.invalidate` is deliberately not wired.** canopy raises that frame only
from signals on canopy's own model rows; ace-web's opp data lives in Google
Drive, which canopy knows nothing about, so nothing could ever publish an
`opp://…` invalidation and a handler would be dead code that reads as live.
ace-web's freshness mechanism is the Drive Changes API poll behind the opp
cache. Joining the two would need canopy to expose a producer API plus a "who
may tell whom to refresh" design — a design question, not wiring.

## ace-web's view of canopy's API is generated

`frontend/src/api/canopy-generated.ts` is generated from canopy-web's OpenAPI
schema by `npm run gen:canopy-api` (`frontend/scripts/gen-canopy-contract.mjs`),
so a canopy rename is a compile error rather than a silent runtime
mis-comparison. Don't hand-map canopy responses with casts.

- **`CONSUMED` in that script is the contract surface** — the explicit list of
  canopy operations ace-web calls; the script prunes the schema to them. Calling
  a new canopy endpoint means adding a line there, which is the moment to notice
  the coupling widening. Its paths must match the deployed schema's path keys
  exactly: base-relative `/api/...`, the same suffix `api.ts` appends to
  `CanopyStatus.base_url` (any deploy prefix lives in `base_url`, never in a
  path key). `frontend/src/api/__tests__/canopy-contract.test.ts` pins that the
  committed file is keyed on exactly these paths.
- **A listed operation canopy no longer serves is fatal**, on purpose: a silent
  skip would regenerate smaller, pass `tsc`, and 404 at runtime.
- The one unverified field: `EmdashSessionOut.recent_messages` is
  `readonly unknown[]` in canopy's own schema, so `api.ts::listActiveRuns`
  narrows `.text` explicitly.
- **Drift is checked daily, not on PRs** (`.github/workflows/canopy-contract-drift.yml`):
  regenerating needs the deployed schema over the network, so as a required
  check a canopy deploy or outage could block an unrelated ace-web PR.
  It fails only when ace-web no longer compiles against the deployed schema.
- **Transport.** `frontend/src/canopy/{token,client,ws}.ts` use the
  `canopy-client` package's primitives, deliberately not its bundled client:
  `CanopyChatPanel` needs `get(force)` to rate-limit forced token refreshes on
  reconnect. Ours alone: `createCanopySession` and the `/api/harness/*` reads.

## The host grant: canopy's agent calls our MCP as the visitor

Host grant contract v1, all crypto and checks from the canopy SDK; the module
docstring of `apps/canopy/grant.py` is the walkthrough. **ace-web issues the
grant; canopy only redeems it.**

1. The SPA's token mint sends `?page=<path>`. On a page in `grant.PAGE_SCOPES`
   the arrival also carries an ID-JAG for that page's scopes. The browser names
   its page; **what a page grants comes only from our registry**
   (`grant.scopes_for_page`) — the SDK's key mode (`PAGE_MODE = "key"` +
   `PAGE_PATTERNS`), used because an SPA has no server-rendered route to sign.
   That is why a page may only ever grant reads the visitor could already make.
2. canopy redeems it at `/api/canopy/oauth/token` (the SDK's jwt-bearer view,
   `private_key_jwt` + DPoP, `config/urls.py`) for a DPoP-bound token stored in
   the SDK's own `canopy_host_*` tables — never as a `PersonalToken`.
3. canopy calls `/api/mcp/` with `Authorization: DPoP`. `grant.mcp_app` (the
   SDK's DPoP gate, mounted in `config/asgi.py`) resolves it;
   `DelegatedToolScope` (`grant.tool_scope_middleware`) shows and allows only
   `SCOPE_TOOLS` for its scopes, answering a disallowed tool exactly like an
   unknown one; the in-process call runs as the visitor via
   `grant.current_delegation()` in `apps/api/auth.py::DjangoSessionAuth._authenticate_delegated`,
   which also refuses anything but GET/HEAD. Every workspace-membership check
   then applies as it would to the visitor.

Registered today: page `opp-workbench` → scope `opps:read` → the read-only opp
tools (never `seeded_run`, never session or video tools). The page key's name is
a contract with canopy (page-state `surface`, `probe.PROBE_PAGE`) — don't rename
it. Add a page only where "the agent may read what this person is looking at, as
them" is obviously fine.

**Off until `CANOPY_CLIENT_ID` is set** (canopy's client-metadata URL): no
ID-JAG issued, the token endpoint refuses, the discovery documents 404, DPoP
requests get 401. Running it also needs an ALB rule sending
`/.well-known/oauth-{authorization-server,protected-resource}/ace*` to this
service (RFC 8414 puts discovery at the site root, which the `/ace/*` rule does
not match, and the CI role cannot write listener rules — `grant.authorization_server_metadata`,
`grant.protected_resource_metadata`), and canopy's `ace-web` site row naming our
issuer + MCP resource. Tests: `tests/test_canopy_host_grant.py`, built on the
SDK's conformance fixtures.

### canopy's live probe

With `CANOPY_PROBE_ENABLED` (on in `deploy/aws/ace-web.cfn.yaml`), canopy POSTs
`/api/canopy/oauth/probe` (SDK `probe_endpoint`, canopy's client only) for a real
ID-JAG for ONE fixed principal and walks the whole grant chain on a schedule:
`list_opps` on the probe workspace must succeed with `[]`, a tool outside
`opps:read` (`probe.PROBE_DENIED_TOOL`) must be refused, and the token must be
useless without its DPoP key. Configuration: `apps/canopy/probe.py` +
`config/canopy_host.py::_probe`.

- The principal is `canopy-probe@probe.invalid` — `.invalid` TLD so no Connect
  login can carry it, unusable password, not staff — a **viewer of only the
  `canopy-probe` workspace**, whose empty Drive root makes reads succeed without
  touching Drive (`probe.ensure_principal`, which never grants more than it
  finds missing). Created by migration `ace_workspaces.0010` (deploy with
  `run_migrations: true`; it acts only on a DB that has `dimagi-team`, so
  fresh/dev/test DBs use `manage.py ensure_canopy_probe`).
- `probe.subject()` answers `""` — probe 404, absent from metadata — until that
  user exists.
- **Never point the probe at a real person or give it a real workspace.**
  Commands that walk every workspace must skip `canopy-probe`.
- Tests: `tests/test_canopy_probe.py`.

### site.json

`/api/canopy/site.json` (the SDK's `site_document` view, `config/urls.py`) is
ace-web's signed self-description — `iss` `ace-web` plus origins, JWKS URL,
issuer, MCP resource, and the `PAGE_SCOPES` pages titled by `grant.PAGE_TITLES`
— signed with the JWKS key. It sits **beside the JWKS**, where canopy looks;
canopy's Host sites page can fill a registration from it but never applies it on
its own. It is **not** at `/.well-known/canopy-site.json`: that root path on the
shared labs host belongs to connect-labs. Tests:
`tests/test_canopy_site_document.py`.

## Programmatic runs execute on canopy

ace-web runs no Claude and stores no one's Claude login. Every run caller
(`apps/opps/api.py::seeded_run`, the library-run start, session resume, the
post-deploy sweep, auto-continue) goes through **one seam**,
`apps/canopy/run_dispatch.py::start_turn(assistant_message_id, actor=None)`.
In tests, monkeypatch `apps.canopy.run_dispatch.start_turn`.

- With run execution on (`run_dispatch.enabled()`: `CANOPY_RUN_EXECUTION` +
  `CANOPY_BASE_URL` + `CANOPY_SIGNING_KEY`) it enqueues a **session-targeted**
  canopy Turn that a canopy runner executes, sent with `origin: "ace_web"`
  (`client.RUN_ORIGIN`) so canopy's source-aware routing can see it. Never
  agent-targeted: canopy's `one_executing_turn_per_agent` would serialise every
  ACE run in the fleet. Keep `CANOPY_RUN_EXECUTION` off on any deployment
  without a session-capable canopy runner — every turn would sit queued forever.
- Off, the run's assistant message is marked failed (`RUN_EXECUTION_OFF`) rather
  than left `pending` with nothing driving it. Dispatch failures are written with
  the `canopy-dispatch:` prefix, which deliberately does not start with
  "cancelled" so `Session.resumable_after_deploy` never re-resumes them in a loop.
- A successful dispatch stamps `driver_heartbeat_at`, or the run would be born
  matching `Session.interrupted()`.
- Run metadata (`run_dispatch._run_metadata`) mirrors `api.sessions`'
  `origin_key` derivation exactly — keep the two in step. Runs and chats use
  separate create helpers (`client.create_run_session` vs `create_session`) so
  one's metadata rules never leak into the other.

### Who a turn runs as

- **Nobody clicked it → the run's owner** (`run_dispatch.actor_email`): the
  run's first turn, the post-deploy sweep, auto-continue, and background reads
  (progress, transcripts).
- **A person caused it → that person**: `start_turn(..., actor=request.user)`,
  today `POST /api/w/{ws}/sessions/{slug}/resume`
  (`apps/sessions/api.py::resume_run`). The turn is dispatched into a canopy
  session **the clicker owns, never the owner's**: a turn sent into an
  owner/admin-started canopy session runs in its full profile (canopy
  `session_writer`), so reusing it would hand any member ACE's authority. The
  old session's dead turn is stopped *as its holder* (a stop, never a send).
  `Session.canopy_session_actor` records who holds `canopy_session_id` (blank =
  owner). Tests: `tests/test_resume_acts_as_clicker.py`.
- **Preflight before anything is written** (`run_dispatch.preflight_run_actor`,
  for run-starting actions only): a person canopy resolves to a contact is
  refused 409 `run_actor_unresolvable` (canopy confines contacts to read mode,
  so the run would be accepted and never execute); canopy unreachable → 502
  `run_actor_unverified`. Ordinary chat for a contact is deliberately not gated.
- **The bulk post-deploy sweep borrows each owner's authority**, so
  `POST …/sessions/resume-interrupted` is limited to a workspace owner, staff, or
  an email in `ACE_RESUME_SWEEP_CALLERS` (`apps/sessions/api.py::may_run_resume_sweep`;
  anyone else gets 403 `resume_sweep_forbidden`). A member who wants one run back
  uses `/resume`, which runs as them. Tests: `tests/test_resume_sweep_authority.py`.

### Keeping runs moving and visible

- **Three restart cases.** `Session.interrupted()` and
  `Session.resumable_after_deploy()` (dead or deploy-cancelled turns,
  age-bounded) are resumed by the post-deploy sweep. A turn that **ended
  normally with phases left** is continued by
  `apps/canopy/run_continue.py::continue_ended_runs` (`POST …/sessions/continue-ended`,
  after deploy, and every 10 minutes by ace-web's own clock, `apps/canopy/run_clock.py`,
  for the workspaces in `ACE_RUN_CONTINUE_WORKSPACES`). It judges only ace-web's own
  `Session` rows that it dispatched with `/ace:run`, never canopy's session list;
  its module docstring lists every case it refuses (review mode, broken phase,
  `[BLOCKER]`, Phase 9's human award gate, no-progress streak, age window).
- **Execution state.** `apps/canopy/run_state.py` maps canopy turn status onto a
  run state; `no_runner_configured` / `waiting_for_runner` are normal states,
  not errors, and must not render as "queued". Reconciled on read
  (`GET …/sessions/{slug}/execution`) and by `manage.py reconcile_canopy_runs` —
  ace-web has no worker.
- **Transcripts** (`apps/canopy/transcripts.py`, module docstring) are read as
  plaintext NDJSON with `urllib`, refusing any content-encoded response and
  capping at `CANOPY_TRANSCRIPT_MAX_BYTES`: a silently truncated transcript is a
  wrong cost number with no symptom. `apps/ingest/sources.py` caches the
  composed local-prefix + canopy-turns bytes in a separate row; never overwrite
  the local transcript with canopy's.
- **Deploys do not kill runs** (they execute on canopy); Drive's
  `run_state.yaml` is the durable record a resumed or continued run reads.
- **Active runs** (`frontend/src/components/ActiveRuns.tsx`) reads canopy's
  `/api/harness/sessions` **plus** `/api/harness/turns/`: the sessions feed is
  emdash-derived and cannot see the cloud runner.

## What `apps/sessions` is for

ace-web has no interactive chat UI of its own. `apps/sessions` is not a legacy
chat app to delete: `Session` / `Message` / `SessionParticipant` /
`IngestUpload` are the record of every programmatic ACE run — the MCP-exposed
`seeded_run`, resume / auto-continue, cost and structure (`apps.ingest`), and
workspace activity (`apps.activity`) all depend on them. See
`apps/sessions/models.py`'s module docstring. `apps.sessions.models.generate_share_token`
must stay while migration `0001` references it.
