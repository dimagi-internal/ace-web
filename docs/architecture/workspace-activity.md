# Workspace Activity

The workspace's "what's running right now?" view: one row per opp's most recent
run, at `/w/<slug>/activity` (first item in the workspace nav,
`frontend/src/components/TopNav.tsx`). Start at
`apps/activity/workspace_activity.py::list_workspace_activity` and
`frontend/src/pages/WorkspaceActivityPage.tsx`.

## Design constraint: observable facts only

Plugin runs break all the time and liveness cannot be probed reliably from
outside, so the view never claims a run is alive, stuck or finished. Every
`ActivityRow` field is something observed in Drive or in ace-web's DB.

| Don't say | Say |
|---|---|
| "Running" / "Broken" / "Stuck" | "last update 3m ago" |
| `is_alive` / `is_running` fields | (don't carry such a field at all) |
| status badges | recency-based opacity fade (bright when recent, faded after an hour) — never hides a row |
| "Laptop" / "Cloud" | `ace-web` (an active Session was found) / `Drive only` (none) |
| "complete" inferred from no current phase | nothing — `current_phase=None` could mean finished, crashed or between phases |

A `Drive only` row could be a laptop run, a stranded session, an automation
account or two runners racing; describe what was observed, not what is
suspected. Some legitimate steps take many minutes, so a stale timestamp is not
"broken" either. Keep this discipline when adding columns.

## Data

`GET /api/w/<slug>/activity/runs` (`apps/activity/api.py::workspace_activity`)
→ `{rows, server_now}`. Built from:

- `apps.opps.api.list_opp_cards(workspace)` — one card per opp; opps with no
  run yet are skipped (they show in the opp list, not here); archived runs are
  skipped (`apps/opps/archive.py::archived_map`).
- `lifecycle_status` is `in_progress` when the card has a current phase, else
  `no-active-phase` — the only two things the list honestly knows without an
  extra Drive read per opp. In-progress rows always appear; others appear only
  if touched within `_RECENT_WINDOW` (24h), and not at all when the caller
  passes `include_completed=false`.
- `detect_source(...)` — an **active** `Session` bound to
  `(workspace, opp_slug, opp_run_id)` → `ace-web` + its owner's email;
  otherwise `drive-only`. Workspace-scoped so tenants sharing an opp slug never
  leak into each other.
- `phase_url` deep-links to the Phase view (`/w/<slug>/opps/<opp>?run_id=<id>`),
  the canonical opp drill-down — row clicks go there, not to the Workbench.
- `server_now` lets the page compute "N ago" against the server clock, so
  client clock skew can't distort deltas.

Rows sort by `last_activity_at` (the `run_state.yaml` modifiedTime) desc;
`limit` defaults to `DEFAULT_LIMIT`, capped at `MAX_LIMIT`.

## Operational notes

- Request-time only, no background worker. Cost per request: one (cached) opp
  card read + one Session lookup per opp — the same shape as the opp list.
- The page re-fetches every 30s (`REFRESH_MS`), has a manual refresh, and ticks
  a 1s interval so "N ago" labels advance between fetches.

## Troubleshooting

- **No rows although the opp list has opps** — those opps have no run yet, or
  their latest run is archived.
- **`Drive only` for a run someone started in ace-web** — `detect_source`
  matches only `status="active"` Sessions; an archived or closed Session no
  longer counts.
- **"Last update" shows "—"** — the card had no `last_activity_at`
  (`run_state.yaml` without a modifiedTime). Investigate at the Drive level.

## Not built: heartbeat

A plugin heartbeat (the runner pinging ace-web every ~30s while alive) would
let the view promote "last update Nm ago" to "actively running". It is the
upgrade path if people consistently cannot tell a stalled row from a
mid-thinking one; until then the view ships facts and lets the reader
interpret.

## The timeline feed (same app)

`GET /api/w/<slug>/activity` (`apps/activity/api.py::get_activity_feed`) is a
different surface: a chat + verdict event stream used by the Timeline view
(`frontend/src/components/views/TimelineView.tsx`). Chat events are the caller's
visible Sessions; verdict events come from a lean per-opp Drive scan
(`apps/opps/sync.py::list_opp_events_lean`) cached for `DRIVE_CACHE_SECONDS`
(`apps/activity/views.py::_drive_events_cached`). A Drive failure on one opp
drops that opp's events rather than failing the feed.
