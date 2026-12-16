# Realtime: WebSockets, presence, Channels and Redis

ace-web serves two WebSocket surfaces over Django Channels with a Redis channel
layer: the opp Workbench socket and cross-app viewer presence. Interactive chat
is canopy's own socket (see `docs/architecture/canopy.md`), not ace-web's. Start
reading at `config/asgi.py`, then `apps/common/channels_auth.py`,
`apps/opps/consumers.py` and `apps/presence/consumers.py`.

## The ASGI stack

- `config/asgi.py::application` is a Starlette `Router`: `<FORCE_SCRIPT_NAME>/api/mcp`
  goes to the FastMCP app (behind the canopy grant's DPoP gate —
  `docs/architecture/mcp-surface.md`); everything else goes to the Channels
  `ProtocolTypeRouter`. That router runs before Django, so it sees the raw path
  and must prepend the script name itself.
- WebSocket routes are the union of `apps/opps/routing.py`
  (`ws/w/<workspace>/opps/<slug>/` and
  `ws/w/<workspace>/opps/<slug>/runs/<run_id>/`, `OppConsumer`) and
  `apps/presence/routing.py` (`ws/presence/`, `PresenceConsumer`). Patterns have
  **no `/ace` prefix** (see below).
- Order: `AllowedHostsOriginValidator(AceSessionAuthMiddleware(URLRouter(...)))`.
  The origin check is outside auth on purpose: cross-origin probes are rejected
  before any session-store lookup, so a misbehaving client hammering the
  handshake does not also hammer the database.

## Channels layer and Redis

- `CHANNEL_LAYERS` is `channels_redis.core.RedisChannelLayer` on `REDIS_URL`
  (`config/settings/base.py`; `REDIS_AUTH_TOKEN` is spliced into the URL by
  `config/redis_url.py`). The same Redis backs presence hashes through
  `apps/common/redis_client.py::get_redis` (one cached async client per
  process; re-creating it per call leaks sockets).
- **The service runs more than one ECS task** (`DesiredCount` in
  `deploy/aws/ace-web.cfn.yaml`). Any group broadcast must go through the Redis
  layer and any new in-process state must be cross-task safe — an in-memory
  layer or a module-level dict silently loses half the clients.
- Tests use `InMemoryChannelLayer` (`config/settings/test.py`, `e2e.py`), and
  `config/asgi_e2e.py` swaps `redis_client.get_redis` for a process-local
  fakeredis.
- **The Redis keyspace is shared with canopy-web** (same labs ElastiCache). Any
  client-influenced key must be namespaced and validated so an ace-web user
  cannot read or write canopy's keys — see presence rule 2 below.

## WebSocket authentication

Django's `AuthenticationMiddleware` never runs on a WebSocket handshake, so
`apps/common/channels_auth.py::AceSessionAuthMiddleware` resolves
`scope["user"]` itself:

- Parse **every** `cookie` header (HTTP/2 and proxies may split them), read
  `settings.SESSION_COOKIE_NAME` — tenant-specific, `sessionid_ace` in
  `config/settings/connectlabs.py`, so ace-web and other apps can share the labs
  host — load the DB `SessionStore`, and call Django's `get_user` on a shim
  request.
- Any failure (stale cookie, DB blip, corrupted session) falls through to
  `AnonymousUser`; the consumer then closes with **4001**, which the client
  treats as "sign in again". A handshake is a bad place for a 500.
- Every consumer must check `scope["user"].is_authenticated` in `connect()` and
  close 4001 otherwise. Authentication is not authorization — each consumer
  must do its own resource check (see OppConsumer and presence below).
- Tests: `apps/common/tests/test_channels_auth.py` (valid/missing/bad cookie,
  wrong cookie name, split headers, corrupted session).

## The `/ace/ws/` prefix

ace-web lives under `/ace/*` on the shared labs ALB. `FORCE_SCRIPT_NAME="/ace"`
fixes Django's HTTP URL resolution but **does not apply to Channels routing**,
which matches the raw `scope["path"]`. So the prefix is stripped in front of the
app, once per environment, and the routing stays deployment-agnostic:

- prod: `frontend/nginx.prod.conf` `location /ace/ws/` →
  `proxy_pass http://127.0.0.1:8000/ws/` — the trailing slash is load-bearing
  (it replaces the prefix instead of appending); `proxy_http_version 1.1` plus
  `Upgrade` / `Connection: upgrade` are required for the upgrade; long
  read/send timeouts keep idle sockets alive between heartbeats.
- dev: the `/ace/ws` entry in `frontend/vite.config.ts` (`ws: true` + rewrite).
- e2e: `config/asgi_e2e.py::application` strips `/ace` from websocket scopes.

Don't "fix" this by registering `/ace/...` patterns, accepting both forms, or
adding an ASGI path-rewrite middleware: each couples the code to the deployment
or creates a second place to keep in sync. Consumer tests connect to the bare
`/ws/...` path, so a prefix mismatch passes the suite and fails only in a
browser — check through the proxy when you add a socket. The client builds
socket URLs with `frontend/src/lib/wsUrl.ts`.

## OppConsumer (the Workbench socket)

`apps/opps/consumers.py::OppConsumer` serves
`ws/w/<workspace>/opps/<slug>/[runs/<run_id>/]`, joins the group
`consumers.group_name(workspace, slug, run_id)` and relays group events to the
page (`frontend/src/hooks/useOppSocket.ts`, which takes the workspace slug from
the route and opens no socket without one):

- `decision.edit` / `decision.revert` frames from a client write the shared
  Redis edit buffer (`apps/opps/decisions_buffer.py`, key
  `decisions:edits:<workspace>:<slug>:<run_id>`, segments percent-encoded,
  24h TTL) and broadcast `decision.edited` / `decision.reverted` to the
  group. The buffer is what a later decisions commit reads as the edit set
  (`apps/opps/decision_overrides.py::save_decision_overrides`, called with the
  workspace of the `POST .../decision-overrides` request); a fork clears it.
- It also forwards `opp.updated` (refetch the snapshot), but no production code
  emits that event: `apps/sessions/opp_broadcast.py::maybe_emit_opp_updated` has
  no caller (it addresses the session's workspace group and skips a session
  with no workspace). Opp freshness comes from the Drive-backed opp cache
  instead.

Authorization (module docstring of `apps/opps/consumers.py`), all through
`apps/workspaces/permissions.can` by capability:

1. **Joining needs `read`** in the URL's workspace. A non-member and an unknown
   workspace are both closed with **4003** (`CLOSE_FORBIDDEN`) before accept —
   the same code either way, so the socket never confirms a workspace exists.
   The client does not retry a 4003.
2. **Every write frame needs `decisions.write`**, checked live on the frame,
   never cached at connect. A viewer (or an editor demoted mid-session) gets a
   `decision.rejected` frame and nothing reaches the buffer or the group.
3. **Membership is re-checked live before each relayed event**, as presence
   does on every enter: a member removed mid-session is dropped from the group
   and closed 4003 at the next broadcast instead of listening until the tab
   closes.
4. **Group and buffer key both carry the workspace**, so two workspaces with
   the same opp slug share neither. The group name is a hash of
   `(workspace, slug, run)` and the key segments are percent-encoded, so no
   slug containing `.` or `:` can collide two triples onto one group or key;
   `decisions_buffer` refuses an empty workspace.

## Cross-app viewer presence

The "who else is viewing this" badge. One shared frontend module,
`canopy-ui/presence` (`PresenceBadge`, `usePresence`, `pageKeyFor`), mounted
once in the shell (`frontend/src/components/TopNav.tsx`) so no page knows about
it; a per-app Channels backend writes to that app's Redis. ace-web's backend is
`apps/presence/`; ace-web's route table for grouping is
`frontend/src/presence/routes.ts` (first match wins; every step of a run
collapses onto the run's key, so people on different steps of one run find each
other). Rosters are per app — a page open in both apps shows two independent
rosters.

A WebSocket, not polling, because the disconnect is the departure signal; a
poller shows people who left until a TTL expires, and a roster that is
confidently wrong is one people stop trusting. One socket per tab; navigation
sends a new `presence.enter` that re-keys it rather than reconnecting.

### Page keys (`apps/presence/keys.py`)

A page key is `<app>:<workspace>:<resource>` (resource may contain `:`),
**client-supplied**, so `parse_page_key` rejects — never coerces — anything
malformed: per-segment charsets, a length cap (`MAX_PAGE_KEY_LEN`), and a
`None` that callers must treat as "reject this frame". Pages that belong to no
workspace use `GLOBAL_SENTINEL = "~global"`; the leading `~` cannot match
`WORKSPACE_RE`, so no real slug collides with it. `group_name` **hashes** the
key (Channels group names forbid `:` and `/`; sanitising would let two keys
collide). These constants are a cross-app contract with canopy-web's presence
module and `frontend/src/presence/routes.ts` — change them together.

### Security rules (`apps/presence/consumers.py` module docstring)

1. **Membership is checked live on every `presence.enter`**, never cached for
   the socket's life (`_workspace_allowed`). A rejected enter — malformed key,
   foreign app, lost membership — also tears down the group the connection
   holds, so a member removed mid-session stops receiving that roster. The
   global sentinel is allowed only if no real workspace is named `~global`
   (workspace creation enforces no charset; charset check and this check are
   both needed).
2. **The app segment is pinned** to `APP = "ace"`; a `canopy:…` key would
   otherwise let an ace-web user read and inject into canopy's rosters in the
   shared Redis with no membership check. Rejections are silent: confirming
   which keys or apps exist is itself a leak.
3. **Visibility is enforced server-side.** A user with `show_presence=False`
   (`apps/presence/models.py::PresencePreference`; no row = visible) joins the
   group so they still see others but is never written to Redis, and any prior
   field is actively removed. Visibility is re-read on every `presence.enter`;
   the Settings toggle makes every open tab reconnect and re-enter at once
   (`frontend/src/presence/events.ts` same-tab event + `BroadcastChannel`,
   `usePresenceReconnectNonce.ts` keying the badge subtree), so opting out means
   out in every tab, not "out after you next navigate".
4. The canonical key is rebuilt from the parsed, stripped segments so
   whitespace variants cannot fragment a roster.

The preference API is `GET/PATCH /api/me/presence-preference`
(`apps/presence/api.py`, session auth).

### State (`apps/presence/store.py`)

- One Redis HASH per page key, `presence:<page_key>`. Fields are
  **per connection** (`<user_id>.<connection_id>`), so closing one of two tabs
  does not evict you from the other; the reader dedupes by user, and a user is
  idle only if every connection is idle. Values carry the absolute expiry plus
  name/email inline, so building a roster costs no DB query.
- `roster()` sweeps expired fields lazily on read (no janitor job). **Known
  race:** a touch landing between `HGETALL` and the `HDEL` can evict a fresh
  field; it self-heals on the next heartbeat. Accepted — fixing it needs
  WATCH/MULTI or Lua for a badge that flickers once.
- **Timings are tuned together** — heartbeat 20s (client, `canopy-ui`), field
  TTL 60s, key TTL 120s (`FIELD_TTL_SECONDS`, `KEY_TTL_SECONDS`). The field TTL
  gives two missed heartbeats of slack; the key TTL is leak insurance if every
  client vanishes. Don't change one alone.
- Idle: the client marks itself idle after the tab has been hidden for a while
  and clears it on return; the server broadcasts only on an idle transition,
  not on every keepalive.
- On any roster change every connection recomputes the roster itself (the
  `self` flag is per recipient), which is cheap at tens of viewers.

### Failure behaviour

Presence must never break a page. Every Redis call in the consumer goes through
`_redis`, which logs and degrades to "nobody here" instead of killing the
consumer; a socket that cannot connect renders no badge, no error, no retry
storm. The frontend route table decodes path segments without throwing
(`routes.ts::safeDecode`) because it runs above the router with no error
boundary.

### Testing rule

Tests stand in fakeredis by monkeypatching `apps.common.redis_client.get_redis`.
That only works because callers **import the module**
(`from apps.common import redis_client`) and call `redis_client.get_redis()` at
call time; `from apps.common.redis_client import get_redis` binds the real
function at import and the patch silently misses (tests then hit a real Redis or
hang). Consumer tests use `channels.testing.WebsocketCommunicator`
(`apps/presence/tests/`).

## Time-driven UI state

React re-renders on state and props, not on the clock. Any UI whose state flips
because time passed (idle markers, "N minutes ago", cooldowns, lock expiry)
needs an explicit `setTimeout` / `setInterval` that bumps state at the
transition, cleared on unmount and when its inputs change; otherwise it changes
only when something unrelated happens to re-render it.
