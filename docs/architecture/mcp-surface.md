# MCP surface

ace-web exposes a curated set of its v2 API routes as MCP tools at `/api/mcp/`
(`/ace/api/mcp/` on labs), so agents call ace-web as native tools rather than
raw REST. Start in `apps/api/mcp_server.py` (module docstring) and
`config/asgi.py`.

## How it works

- `apps/api/mcp_server.py::build_mcp` builds a FastMCP server with
  `FastMCP.from_openapi` from the live Ninja OpenAPI schema, once at ASGI
  startup (restart after changing which routes are exposed).
  `_stringify_response_codes` converts Ninja's integer status codes to the
  strings FastMCP's parser requires.
- **Tool calls run in-process**: the httpx client's transport is an
  `httpx.ASGITransport` bound to Django's ASGI app
  (`_build_inprocess_client`), so a call goes through Django's full middleware
  and view stack — auth, tenancy, role checks — with no network self-call. Its
  Host is still checked against `ALLOWED_HOSTS`, so `_inprocess_host` picks a
  concrete allowed host; don't hard-code a bogus one.
- Transport is Streamable HTTP. `build_http_app` returns the Starlette app,
  mounted in `config/asgi.py` at `<FORCE_SCRIPT_NAME>/api/mcp` ahead of the
  Channels/Django catch-all (that router runs before Django, so it adds the
  `/ace` prefix itself). Django URL routing is not used: the MCP app is not a
  Django view.
- A client that ends its session while its listening stream is open is not an
  error: the MCP library logs one, and `_not_a_session_ending` drops it
  (`apps/api/tests/test_mcp_session_end.py`).

## Which routes are tools

A route opts in with `openapi_extra={"x-mcp-expose": True}` on its Ninja
decorator; `_route_map_fn` maps opted-in routes to `MCPType.TOOL` (whatever the
method) and excludes the rest. The list of tools is therefore
`grep -rn 'x-mcp-expose' apps/` — today the opp Workbench reads and
`seeded_run` (`apps/opps/api.py`), session list/detail (`apps/sessions/api.py`),
the videos reads (`apps/videos/api.py`) and the weekly area-usage report
(`apps/analytics/api.py`, Dimagi staff only). Tool names are the operationIds
FastMCP derives (`apps_opps_api_get_step` …); other code depends on them by name
(`apps/canopy/grant.py::SCOPE_TOOLS`, `apps/canopy/probe.py`, the page-state
`backing_tool` — `docs/architecture/canopy.md`), so renaming a view function
renames a tool.

**`seeded_run` is the one write** (a POST that starts a run; it preflights the
caller in canopy — `docs/architecture/canopy.md` § Programmatic runs). Expose
another write only deliberately: every exposed route is callable by any PAT
holder with access to the workspace.

## Auth

- **Personal tokens.** The caller sends `Authorization: Bearer <PersonalToken>`.
  FastMCP's own header forwarding strips `authorization`, so
  `_BearerPassthrough` reads the live MCP request on every call and re-injects
  the bearer onto the in-process request; `apps/api/auth.py::DjangoSessionAuth`
  validates it and the tool runs as the token's owner, with every per-workspace
  membership and role check. Bearer requests skip CSRF (stateless). A call with
  no request context goes out unauthenticated and gets 401.
- **canopy-delegated calls (host grant).** With `CANOPY_CLIENT_ID` set, canopy's
  agent may call AS a signed-in visitor with `Authorization: DPoP` + a proof.
  `apps/canopy/grant.py::mcp_app` (the SDK's DPoP gate) verifies it;
  `DelegatedToolScope` exposes and allows only that token's `SCOPE_TOOLS`; the
  bearer is NOT forwarded — the in-process request runs as the visitor via
  `grant.current_delegation()`, GET/HEAD only. PAT callers are unaffected.
  Full chain and canopy's live probe of it: `docs/architecture/canopy.md` §
  The host grant.

## Connecting a client

```json
{
  "ace-web": {
    "url": "https://labs.connect.dimagi.com/ace/api/mcp/",
    "headers": { "Authorization": "Bearer <your-personal-token>" }
  }
}
```

Mint a personal token on the Settings page (`frontend/src/pages/SettingsPage.tsx`)
or `POST /api/tokens/` with a session cookie. Locally the endpoint is `http://localhost:8000/api/mcp/`
with a token minted on the local instance.

## Tests

`apps/api/tests/test_mcp_server.py` (tool registration, the opt-in filter,
bearer passthrough); `tests/test_canopy_host_grant.py` (the delegated path).
