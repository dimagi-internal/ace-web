"""Labs end-to-end probe.

Walks every UI surface on a deployed ace-web (labs by default), capturing
HTTP errors, JS errors, error-UI text, and a full-page screenshot per step.
Writes a structured JSON report + per-step PNGs to ``qa-results/<timestamp>/``.

Design choice — scripted, not LLM-driven
=========================================
The probe is deterministic so it's cheap to re-run on every deploy. It's
not trying to make taste judgments about "does this look right"; it's
checking the load-bearing claims:

- Did the page navigate?
- Did the SPA shell render real content (not just nav + "Loading…")?
- Did the API surface 4xx/5xx?
- Did React or the browser log errors?
- Did the page render an error overlay ("Something went wrong",
  "Unexpected Application Error")?

The probe surfaces failures with enough context (URL, status, error pre
text, screenshot path) that a human or LLM can dive into specifics. It
doesn't replace eyeballing; it replaces *forgetting* to eyeball.

Auth
====
At startup the probe trades a ``LABS_TOKEN`` PAT for a Django session
cookie via ``POST /api/auth/pat-to-session`` (Bearer header → server
calls ``login()``). The session cookie then drives every subsequent
request: ``ctx.request.*`` API calls, ``page.goto()`` page loads, and
critically the Channels WebSocket handshakes (browsers can't set custom
headers on WS, so cookie auth is the only path that lets the SPA's
real-time data load in a headless probe).

The PAT must belong to a workspace member (typically the bot identity
``ace@dimagi-ai.com``). Mint one via ``/ace:ace-web-pat-mint`` and
export ``LABS_TOKEN`` to the raw value. For local dev you can also mint
directly via the Django shell, e.g.:

    PersonalToken.create_for_user(user=bot, label="probe-local")

Usage
=====
    # Default: hit labs with a pre-minted PAT
    LABS_TOKEN=<pat> uv run --extra walkthrough \
        python scripts/qa/labs_probe.py

    # Probe localhost
    LABS_URL=http://localhost:8001/ace LABS_TOKEN=<pat> uv run \
        --extra walkthrough python scripts/qa/labs_probe.py

    # Open every opp, not a sample (minutes longer than one command may run)
    LABS_OPPS=all LABS_TOKEN=<pat> uv run --extra walkthrough \
        python scripts/qa/labs_probe.py

Output
======
    qa-results/<UTC-iso>/
        report.json           full structured results
        report.md             human-readable summary
        <step-name>.png       full-page screenshot per step
"""
from __future__ import annotations

import datetime as dt
import json
import os
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path
from types import SimpleNamespace
from typing import Any

try:
    from playwright.sync_api import Page, sync_playwright
    from playwright.sync_api import TimeoutError as PlaywrightTimeout
except ImportError:
    print("Run with `uv run --extra walkthrough`", file=sys.stderr)
    sys.exit(2)


BASE = os.environ.get("LABS_URL", "https://labs.connect.dimagi.com/ace")
TOKEN = os.environ.get("LABS_TOKEN", "")
WORKSPACE = os.environ.get("LABS_WORKSPACE", "dimagi-team")

#: How many opps to open. Every opp is several seconds, so all of them outlast one command.
#: LABS_OPPS=all opens every one; a number opens that many.
OPP_SAMPLE = 8

#: What a signed-out page is told, on purpose: (status, path).
SIGNED_OUT = frozenset({(401, "/api/auth/me")})

REPO = Path(__file__).resolve().parents[2]
RUN_ID = dt.datetime.now(dt.UTC).strftime("%Y%m%dT%H%M%SZ")
OUT = REPO / "qa-results" / RUN_ID


@dataclass
class StepResult:
    name: str
    path: str
    http_status: int | None = None
    verdict: str = "pending"  # ok | partial | broken | fatal
    preview: str = ""
    bad_responses: list[dict[str, Any]] = field(default_factory=list)
    js_errors: list[str] = field(default_factory=list)
    error_pre_text: str = ""
    fatal: str = ""
    screenshot: str = ""

    def to_dict(self) -> dict:
        return {
            "name": self.name,
            "path": self.path,
            "http_status": self.http_status,
            "verdict": self.verdict,
            "preview": self.preview,
            "bad_responses": self.bad_responses,
            "js_errors": self.js_errors,
            "error_pre_text": self.error_pre_text,
            "fatal": self.fatal,
            "screenshot": self.screenshot,
        }


# ---------------------------------------------------------------------------
# Visit helpers
# ---------------------------------------------------------------------------


def _is_expected(status: int, url: str, expected: frozenset) -> bool:
    path = url.split("?", 1)[0]
    return any(status == s and path.endswith(p) for s, p in expected)


def _capture(page: Page, expected: frozenset = frozenset()) -> tuple[list, list]:
    """Return (bad_responses_list, js_errors_list) — both populated by listeners.

    ``expected`` is the (status, path) answers this page is meant to get; they are not
    reported, and neither is the browser's own console line about each."""
    bad: list[dict] = []
    errs: list[str] = []
    page.on(
        "response",
        lambda r: bad.append({
            "status": r.status,
            "method": r.request.method,
            "url": r.url[r.url.find("/api"):] if "/api/" in r.url else r.url[r.url.rfind("/"):],
        }) if r.status >= 400 and not _is_expected(r.status, r.url, expected) else None,
    )

    def on_console(m) -> None:
        if m.type != "error":
            return
        said = re.search(r"responded with a status of (\d+)", m.text)
        url = (m.location or {}).get("url", "")
        if said and _is_expected(int(said.group(1)), url, expected):
            return
        errs.append(f"[{m.type}] {m.text[:200]}")

    page.on("console", on_console)
    page.on("pageerror", lambda e: errs.append(f"[pageerror] {str(e)[:200]}"))
    return bad, errs


def _classify(body: str, bad: list, errs: list) -> str:
    if "Unexpected Application Error" in body or "Something went wrong" in body:
        return "broken"
    if errs:
        return "broken"
    if bad:
        return "partial"
    return "ok"


#: API paths that timed out twice: reported at the end, so an unread list is never a clean run.
UNREAD: list[str] = []


def api_get(ctx, path: str):
    """GET an API path, tried twice when it times out; then status 0, so the walk goes on."""
    for _ in range(2):
        try:
            return ctx.request.get(f"{BASE}{path}")
        except PlaywrightTimeout as exc:
            print(f"  … GET {path} timed out", file=sys.stderr)
            said = str(exc)[:200]
    UNREAD.append(path)
    return SimpleNamespace(status=0, text=lambda: said, json=dict)


def sample(opps: list[str], asked: str) -> list[str]:
    """The opps to open: the first ``OPP_SAMPLE``, or what LABS_OPPS asks for."""
    if asked == "all":
        return opps
    return opps[: int(asked or OPP_SAMPLE)]


def visit(ctx, name: str, path: str, *, wait_ms: int = 2500,
          expected: frozenset = frozenset()) -> StepResult:
    """Navigate (again, once, after a timeout), wait for paint, classify."""
    page = ctx.new_page()
    bad, errs = _capture(page, expected)
    r = StepResult(name=name, path=path)
    try:
        try:
            resp = page.goto(BASE + path, wait_until="domcontentloaded", timeout=30000)
        except PlaywrightTimeout:
            bad.clear()
            errs.clear()
            resp = page.goto(BASE + path, wait_until="domcontentloaded", timeout=30000)
        r.http_status = resp.status if resp else None
        page.wait_for_timeout(wait_ms)
        # Force-open <details> so error pre text is captured.
        page.evaluate("document.querySelectorAll('details').forEach(d => d.open = true)")
        page.wait_for_timeout(200)
        screenshot_path = OUT / f"{name}.png"
        page.screenshot(path=str(screenshot_path), full_page=True)
        r.screenshot = str(screenshot_path.relative_to(REPO))
        body = page.locator("body").inner_text()
        # Strip nav header for preview readability
        parts = body.split("ace@dimagi-ai.com", 1)
        useful = (parts[1] if len(parts) > 1 else body).strip()[:240].replace("\n", " | ")
        r.preview = useful
        r.bad_responses = bad
        r.js_errors = errs
        pres = page.locator("pre")
        if pres.count() > 0:
            r.error_pre_text = pres.first.inner_text()[:600]
        r.verdict = _classify(body, bad, errs)
    except Exception as e:
        r.fatal = str(e)[:200]
        r.verdict = "fatal"
    finally:
        page.close()
    return r


# ---------------------------------------------------------------------------
# Probe surface — what to walk
# ---------------------------------------------------------------------------


CORE_SURFACES = [
    # name, path
    ("00-home",               "/"),
    ("01-welcome",            "/welcome"),
    ("02-workspace-home",     f"/w/{WORKSPACE}"),
    ("03-opps-list",          f"/w/{WORKSPACE}/opps"),
    ("04-sessions-list",      f"/w/{WORKSPACE}/sessions"),
    ("05-workspace-settings", f"/w/{WORKSPACE}/workspace-settings"),
    ("06-settings",           "/settings"),
    ("07-system-overview",    "/system"),
    ("08-system-pipeline",    "/system?tab=pipeline"),
    ("09-system-agents",      "/system?tab=agents"),
    ("10-system-mcps",        "/system?tab=mcps"),
    ("12-videos-list",        f"/w/{WORKSPACE}/videos"),
    ("13-media-library",      f"/w/{WORKSPACE}/videos/library"),
    ("14-media-library-audio", f"/w/{WORKSPACE}/videos/library?type=audio"),
    ("15-video-templates",    f"/w/{WORKSPACE}/videos/templates"),
]


# View-mode tabs to probe on each opp's workbench page.
OPP_VIEW_MODES = ["phase", "runs"]


def discover_opps(ctx) -> list[str]:
    """Pull opp slugs from the live API directly (more reliable than DOM scraping)."""
    resp = api_get(ctx, f"/api/w/{WORKSPACE}/opps")
    if resp.status != 200:
        return []
    data = resp.json()
    items = data.get("items", []) if isinstance(data, dict) else data
    return [o["slug"] for o in items if "slug" in o]


def discover_sessions(ctx, limit: int = 5) -> list[str]:
    """Pull recent session slugs from the live API."""
    resp = api_get(ctx, f"/api/w/{WORKSPACE}/sessions?limit={limit}")
    if resp.status != 200:
        return []
    data = resp.json()
    items = data.get("items", []) if isinstance(data, dict) else data
    return [s["slug"] for s in items if "slug" in s][:limit]


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------


def _login(ctx) -> bool:
    """Trade the PAT for a session cookie.

    Browsers can't put a custom ``Authorization`` header on WebSocket
    handshakes, so PAT-only auth would leave every Channels-driven
    surface 403'd. Exchanging for a session cookie up front lets the
    same probe run validate both API routes (Bearer-friendly) and
    Channels routes (cookie-only) end-to-end.
    """
    resp = ctx.request.post(
        f"{BASE}/api/auth/pat-to-session",
        headers={"Authorization": f"Bearer {TOKEN}"},
    )
    if resp.status not in (200, 204):
        print(
            f"[auth] pat-to-session FAILED status={resp.status} "
            f"body={resp.text()[:200]}\n"
            "  LABS_TOKEN must be a valid PAT (mint via "
            "/ace:ace-web-pat-mint or the Django shell).",
            file=sys.stderr,
        )
        return False
    # Confirm the session is live by hitting /api/auth/me.
    me_resp = ctx.request.get(f"{BASE}/api/auth/me")
    if me_resp.status != 200:
        print(
            f"[auth] /api/auth/me failed after pat-to-session: "
            f"{me_resp.status}",
            file=sys.stderr,
        )
        return False
    me = me_resp.json()
    print(f"[auth] OK ({me.get('email', '?')})")
    return True


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    print(f"[probe] base={BASE} workspace={WORKSPACE} out={OUT.relative_to(REPO)}")

    if not TOKEN:
        print(
            "LABS_TOKEN not set. Mint a PAT via /ace:ace-web-pat-mint "
            "and export it.",
            file=sys.stderr,
        )
        return 2

    results: list[StepResult] = []

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        ctx = browser.new_context(viewport={"width": 1280, "height": 900})
        if not _login(ctx):
            browser.close()
            return 2

        # Discovery happens before navigation so we know what to drill into.
        opps = discover_opps(ctx)
        sessions = discover_sessions(ctx, limit=3)
        opened = sample(opps, os.environ.get("LABS_OPPS", ""))
        print(f"[discover] opening {len(opened)} of {len(opps)} opps (LABS_OPPS=all for every one): "
              f"{opened} sessions={sessions}")

        # 1. Top-level surfaces
        print("\n=== Core surfaces ===")
        for name, path in CORE_SURFACES:
            r = visit(ctx, name, path)
            results.append(r)
            print(f"  {'✓' if r.verdict == 'ok' else '✗'} {r.verdict:7s} {name:30s} {r.preview[:70]}")

        # 2. Each opp's workbench + view-mode tabs
        print("\n=== Opp workbenches ===")
        for slug in opened:
            base_path = f"/w/{WORKSPACE}/opps/{slug}"
            safe_slug = re.sub(r"[^a-z0-9-]", "_", slug.lower())
            for view in OPP_VIEW_MODES:
                name = f"opp-{safe_slug}-view-{view}"
                r = visit(ctx, name, f"{base_path}?view={view}")
                results.append(r)
                mark = "✓" if r.verdict == "ok" else "✗"
                print(f"  {mark} {r.verdict:7s} {slug:30s} view={view:10s} {r.preview[:50]}")

        # 3. Drill into a specific run of the most-active opp
        if opps:
            slug = opps[0]
            runs_resp = api_get(ctx, f"/api/w/{WORKSPACE}/opps/{slug}/runs")
            if runs_resp.status == 200:
                run_ids = [r["run_id"] for r in runs_resp.json().get("items", [])][:3]
                print(f"\n=== Run drilling (opp={slug}, first 3 of {len(run_ids)}) ===")
                for run_id in run_ids:
                    safe_run = re.sub(r"[^a-z0-9-]", "_", run_id.lower())
                    r = visit(ctx, f"opp-{slug}-run-{safe_run}", f"/w/{WORKSPACE}/opps/{slug}/runs/{run_id}")
                    results.append(r)
                    mark = "✓" if r.verdict == "ok" else "✗"
                    print(f"  {mark} {r.verdict:7s} run={run_id:20s} {r.preview[:50]}")

        # 4. Session structure (non-chat view of each session)
        print(f"\n=== Sessions ({len(sessions)} drilled) ===")
        for slug in sessions:
            short = slug[:8]
            r = visit(ctx, f"session-structure-{short}", f"/w/{WORKSPACE}/chat/{slug}/structure")
            results.append(r)
            mark = "✓" if r.verdict == "ok" else "✗"
            print(f"  {mark} {r.verdict:7s} {short:10s} {r.preview[:70]}")

        # 5. Video template editor (gallery + one editor deep-link if a template exists)
        print("\n=== Video templates ===")
        tmpl_resp = api_get(ctx, f"/api/w/{WORKSPACE}/videos/templates")
        if tmpl_resp.status == 200:
            tmpl_items = tmpl_resp.json() if isinstance(tmpl_resp.json(), list) else []
            if tmpl_items:
                tid = tmpl_items[0].get("id", "")
                if tid:
                    r = visit(ctx, "video-template-editor", f"/w/{WORKSPACE}/videos/templates/{tid}")
                    results.append(r)
                    mark = "✓" if r.verdict == "ok" else "✗"
                    print(f"  {mark} {r.verdict:7s} template={tid:30s} {r.preview[:50]}")
                else:
                    print("  — template found but missing id field; skipping editor drill")
            else:
                print("  — no templates seeded yet; skipping editor drill")
        else:
            print(f"  — templates API returned {tmpl_resp.status}; skipping editor drill")

        # 6. Step deep-link (most-active opp, first phase, first skill)
        if opps:
            slug = opps[0]
            snap_resp = api_get(ctx, f"/api/w/{WORKSPACE}/opps/{slug}")
            if snap_resp.status == 200:
                snap = snap_resp.json()
                run = snap.get("current_run", {})
                steps = run.get("steps", [])
                if steps and run.get("run_id"):
                    run_id = run["run_id"]
                    skill = steps[0].get("skill_name") or steps[0].get("skill")
                    if skill:
                        path = f"/w/{WORKSPACE}/opps/{slug}/runs/{run_id}/steps/{skill}"
                        print(f"\n=== Step deep-link (opp={slug}, run={run_id}, skill={skill}) ===")
                        r = visit(ctx, f"opp-{slug}-step-{skill}", path)
                        results.append(r)
                        mark = "✓" if r.verdict == "ok" else "✗"
                        print(f"  {mark} {r.verdict:7s} {r.preview[:80]}")

        # 7. Opp-vs-opp compare (if >= 2 opps with runs)
        if len(opps) >= 2:
            slug_a, slug_b = opps[0], opps[1]
            path = f"/w/{WORKSPACE}/opps/compare/{slug_a}/{slug_b}"
            print(f"\n=== Opp compare ({slug_a} vs {slug_b}) ===")
            r = visit(ctx, f"opp-compare-{slug_a}-{slug_b}", path)
            results.append(r)
            mark = "✓" if r.verdict == "ok" else "✗"
            print(f"  {mark} {r.verdict:7s} {r.preview[:80]}")

        # 8. Public per-run summary (no auth — used for stakeholder share links)
        if opps:
            slug = opps[0]
            runs_resp = api_get(ctx, f"/api/w/{WORKSPACE}/opps/{slug}/runs")
            if runs_resp.status == 200:
                items = runs_resp.json().get("items", [])
                if items:
                    run_id = items[0]["run_id"]
                    # PUBLIC route — no /w/ prefix, no auth required. Open in
                    # a fresh incognito-ish context so we genuinely test the
                    # no-auth path (the bot's session cookie would mask
                    # auth-related regressions).
                    pub_browser = p.chromium.launch(headless=True)
                    pub_ctx = pub_browser.new_context(viewport={"width": 1280, "height": 900})
                    path = f"/opps/{WORKSPACE}/{slug}/runs/{run_id}/summary"
                    print("\n=== Public summary (no auth) ===")
                    r = visit(pub_ctx, "public-summary", path, expected=SIGNED_OUT)
                    results.append(r)
                    mark = "✓" if r.verdict == "ok" else "✗"
                    print(f"  {mark} {r.verdict:7s} {r.preview[:80]}")
                    pub_browser.close()

        # 9. API coverage cross-check: walk the OpenAPI schema, probe every
        # GET endpoint that doesn't need path params we don't know how to
        # supply. The goal isn't to validate response shape (that's
        # schemathesis's job in CI) — it's to detect endpoints that 5xx
        # because they're calling deleted code, or 404 because they were
        # never mounted.
        print("\n=== API coverage (GET endpoints with no required path params) ===")
        schema_resp = api_get(ctx, "/api/openapi.json")
        if schema_resp.status == 200:
            paths = schema_resp.json().get("paths", {})
            unparametric_gets: list[tuple[str, str]] = []
            for path_str, ops in paths.items():
                # Only test paths with no `{param}` (or where every param
                # is a query, not path). Parametric paths get covered by
                # the UI walk above.
                if "{" in path_str:
                    continue
                if "get" not in ops:
                    continue
                unparametric_gets.append((path_str, ops["get"].get("summary", "")))
            print(f"  {len(unparametric_gets)} unparametric GET paths to probe")
            for path_str, summary in unparametric_gets:
                resp = api_get(ctx, path_str)
                # Anything in [200, 304, 401, 403, 404] is normal (auth gate
                # or genuinely-empty resource). 5xx is the alarm.
                ok = 0 < resp.status < 500
                mark = "✓" if ok else "✗"
                tag = "ok" if ok else f"5xx={resp.status}" if resp.status else "timeout"
                print(f"  {mark} {tag:7s} GET {path_str}")
                if resp.status >= 500:
                    results.append(StepResult(
                        name=f"api-coverage-{path_str.replace('/', '_')}",
                        path=path_str,
                        http_status=resp.status,
                        verdict="broken",
                        bad_responses=[{"status": resp.status, "method": "GET", "url": path_str}],
                        preview=f"summary: {summary}",
                    ))

        browser.close()

    results += [
        StepResult(name=f"api-unread-{i}", path=path, verdict="fatal", fatal="timed out twice")
        for i, path in enumerate(UNREAD, 1)
    ]

    # Write report
    summary = {
        "base": BASE,
        "workspace": WORKSPACE,
        "run_id": RUN_ID,
        "counts": {
            "total": len(results),
            "ok":      sum(1 for r in results if r.verdict == "ok"),
            "partial": sum(1 for r in results if r.verdict == "partial"),
            "broken":  sum(1 for r in results if r.verdict == "broken"),
            "fatal":   sum(1 for r in results if r.verdict == "fatal"),
        },
        "results": [r.to_dict() for r in results],
    }
    (OUT / "report.json").write_text(json.dumps(summary, indent=2))
    _write_markdown(summary, OUT / "report.md")

    print("\n" + "=" * 80)
    print("SUMMARY")
    print("=" * 80)
    c = summary["counts"]
    print(f"  total={c['total']} ok={c['ok']} partial={c['partial']} broken={c['broken']} fatal={c['fatal']}")
    print(f"  report: {OUT.relative_to(REPO)}/report.md")

    broken = [r for r in results if r.verdict in ("broken", "fatal")]
    if broken:
        print("\nFailures:")
        for r in broken:
            print(f"\n  ✗ {r.name} ({r.path})")
            if r.fatal:
                print(f"    FATAL: {r.fatal}")
            for b in r.bad_responses[:3]:
                print(f"    {b['status']} {b['method']} {b['url']}")
            if r.error_pre_text:
                print(f"    ERR: {r.error_pre_text[:200]}")
            for e in r.js_errors[:2]:
                print(f"    JS:  {e[:160]}")

    return 1 if broken else 0


def _write_markdown(summary: dict, path: Path) -> None:
    c = summary["counts"]
    lines = [
        f"# Labs E2E Probe — {summary['run_id']}",
        "",
        f"- Base: `{summary['base']}`",
        f"- Workspace: `{summary['workspace']}`",
        f"- Total: {c['total']} | ✓ {c['ok']} | ⚠ {c['partial']} | ✗ {c['broken']} | 💥 {c['fatal']}",
        "",
        "## Results",
        "",
        "| # | Name | Verdict | Status | Preview |",
        "|---|------|---------|--------|---------|",
    ]
    for i, r in enumerate(summary["results"], 1):
        lines.append(
            f"| {i} | `{r['name']}` | {r['verdict']} | {r['http_status'] or '-'} | "
            f"{r['preview'][:80].replace('|', '/')} |"
        )
    broken = [r for r in summary["results"] if r["verdict"] in ("broken", "fatal")]
    if broken:
        lines += ["", "## Failures", ""]
        for r in broken:
            lines += [
                f"### {r['name']}",
                "",
                f"- Path: `{r['path']}`",
                f"- HTTP: {r['http_status']}",
            ]
            if r.get("fatal"):
                lines.append(f"- Fatal: `{r['fatal']}`")
            if r["bad_responses"]:
                lines.append("- Bad responses:")
                for b in r["bad_responses"][:5]:
                    lines.append(f"  - `{b['status']} {b['method']} {b['url']}`")
            if r["error_pre_text"]:
                lines += ["- Error pre:", "  ```", "  " + r["error_pre_text"][:400].replace("\n", "\n  "), "  ```"]
            if r["js_errors"]:
                lines.append("- JS errors:")
                for e in r["js_errors"][:3]:
                    lines.append(f"  - `{e[:160]}`")
            lines.append("")
            if r["screenshot"]:
                lines += [f"![{r['name']}](../../{r['screenshot']})", ""]
    path.write_text("\n".join(lines))


if __name__ == "__main__":
    sys.exit(main())
