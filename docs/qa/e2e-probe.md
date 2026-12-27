# Labs E2E Probe

A re-runnable Playwright probe that walks every UI surface on a deployed
ace-web, captures HTTP/JS errors + a full-page screenshot per step, and
writes a structured report.

Lives at `scripts/qa/labs_probe.py`. Re-run after every deploy.

## Why scripted, not LLM-driven

The probe is deterministic Playwright: cheap, fast, diffable JSON output.
It checks the load-bearing claims (page loaded, no console errors, no
error-UI overlays, no 4xx/5xx) and takes a screenshot of every step so a
human or LLM can look closer on demand. It misses purely aesthetic or
semantic regressions — it is the *forgetting-to-eyeball* fix, not the
eyeball replacement.

## What it probes

- **Core surfaces** — `CORE_SURFACES` in `scripts/qa/labs_probe.py`: home,
  welcome, workspace home, opps, sessions, workspace settings, settings, the
  System Overview tabs, videos, media library (video + audio), video
  templates.
- **Opps** — the first `OPP_SAMPLE` opps in the list, each in every view mode in `OPP_VIEW_MODES`. `LABS_OPPS=all` opens every opp, `LABS_OPPS=<n>` that many; the run prints how many it left out.
- **Runs** — picks the most-active opp and drills into 3 specific runs.
- **Step deep-link** — opens `/w/<ws>/opps/<slug>/runs/<runId>/steps/<skill>` for one real step.
- **Opp compare** — opens `/w/<ws>/opps/compare/<a>/<b>` between the first two opps.
- **Public summary page** (no auth) — opens the stakeholder-facing per-run summary at `/opps/<ws>/<slug>/runs/<runId>/summary` in a fresh browser context (no cookies) so genuinely-public access is tested. Its 401 from `/api/auth/me` is expected (`SIGNED_OUT`) and not reported.
- **Video template editor** — opens `videos/templates` gallery, then (if any template is seeded) drills into the first template's editor at `videos/templates/:id`.
- **Sessions** — opens 3 recent sessions' structure tab (the non-chat view).
- **API coverage** — walks `/api/openapi.json` and probes every unparametric GET endpoint. Catches dead endpoints (5xx) and "frontend calls a path that was deleted in backend cleanup" regressions.

**Skipped intentionally** — chat interface (user request), generation flows (new opp / fork), `/invite/<token>` and `/share/<token>` (need real tokens — add a fixture if you want them covered).

For each step:
- HTTP status of the navigation
- 4xx/5xx responses captured from API calls
- Console errors + page errors from the browser
- DOM scan for `Unexpected Application Error` / `Something went wrong`
- Full-page screenshot
- First `<pre>` text inside any open `<details>` (captures inline error stacks)

Verdict per step:
- **ok** — clean
- **partial** — bad HTTP responses observed but no error UI
- **broken** — error UI detected OR JS errors
- **fatal** — navigation timed out twice / crashed

## How to run

Prereqs:
- `uv` (project's package manager)
- Playwright browsers installed once: `uv run --extra walkthrough playwright install chromium`
- `LABS_TOKEN` — a Bearer PAT. Mint one via `/ace:ace-web-pat-mint`
  (gh-style loopback browser flow, one-time per machine), then export
  the raw token. See `apps/auth/cli_authorize_views.py` for the
  server side of the mint flow.

```bash
export LABS_TOKEN=...
uv run --extra walkthrough python scripts/qa/labs_probe.py
```

Run against a different target:

```bash
LABS_URL=https://staging.example.com/ace LABS_WORKSPACE=my-team \
  uv run --extra walkthrough python scripts/qa/labs_probe.py
```

## Output

```
qa-results/<UTC-iso>/
    report.json       structured results (counts, per-step verdict, raw error data)
    report.md         human-readable summary with screenshot links
    <step-name>.png   one per probe step
```

The `qa-results/` directory is gitignored. Each run lands in a new
timestamped subdir; nothing is overwritten.

Exit code is 0 when every step is `ok` or `partial`, 1 when any step is
`broken` or `fatal`. Wire to CI when ready.

## Extending the probe

To add a new surface, edit `CORE_SURFACES` in `scripts/qa/labs_probe.py`:

```python
CORE_SURFACES = [
    ...,
    ("12-my-new-page", "/w/{workspace}/my-new-page"),
]
```

For new dynamic drilling (e.g., "expand each member in workspace
settings"), follow the pattern in `main()`:

1. Discover IDs via the live API (`ctx.request.get(...)`).
2. For each ID, call `visit(ctx, name, path)` and append the result.

Each `visit()` call is ~3 seconds including the screenshot, so a probe
of 30-40 steps takes about 90 seconds.

## Reading a failure report

A `broken` step's row in `report.md` includes:

- The exact path that failed
- Any bad responses (`401`, `404`, `500` etc.)
- The inline error stack from React's error boundary (if shown)
- JS errors caught from the browser console
- A link to the full-page screenshot

Most regressions land here as one of three patterns:

1. **Schema/shape mismatch.** Frontend reads `opp.display_name` but
   backend sends `opp.title`. Shows up as a JS error like
   `Cannot read properties of undefined`. Fix: align the backend dict.
2. **Missing endpoint.** A frontend call hits a 404 because the backend
   no longer serves that path. Shows up as `404 GET /api/...` in the row.
3. **Auth/CSRF cookie misconfig.** Every page redirects to `/auth/login`.
   Shows up as either all-broken or a single 401 from `GET /api/auth/me`.

