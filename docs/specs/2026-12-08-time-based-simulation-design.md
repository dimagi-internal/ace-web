# Time-based simulations: a programme shown as it looks at each point in time

Status: shipped (viewer in the opp workbench, schema v2 read). Asked for by Jon Jackson (email, 2026-12-08): "similar to concepts in ACE and canopy
DDD, I want to build a first class concept of a time-based simulation … a complete simulation of this
project over a 4 week period at various points, as it would look at that point (I think we can do this
all with proper snapshots for the most part) … a good way to view a simulation which is a new first
class UI similar to existing UIs … build this in ace-web for now".

The first simulation is the RUTF follow-up survey study (Labs program 10242, continuous plan 13567,
Connect opportunities 2554 survey / 2555 back check, board card CON-597).

## The concept

A **simulation** is a programme played forward over a stated period (here 4 weeks) and frozen at a
series of points in time (**frames**). Each frame shows every surface the way it looks at that moment:
the programme's records, the study plan, the solicitation, the Connect opportunities, a worker's phone,
the monitoring view, back checks. Between frames, a short **event log** says what happened.

It sits beside the two existing time-based ideas:
- a **run** (ACE's build of an opportunity) and its **replay** replay how something was *built*;
- a **DDD video** narrates a *demo* of the finished thing;
- a **simulation** shows how the thing *behaves over time once it runs*.

## Honesty

The viewer draws no provenance badges or tags (Jon, 2026-12-09); the `provenance` fields are still read
but not shown. Honesty is said in plain, low-weight lines instead:

- a step's one provenance line, `ran_for_real` ("Ran for real on 5 Dec: …"), in its details;
- under every capture (and in the panel's details), what the screen is and when it was really captured,
  built from the panel's `shown_on` / `screen` / `signed_in_as` / `captured_at`, e.g. "Connect Web in a
  browser, signed in as ACE Test 5 · captured 10 Dec 2026", plus `played_by` on a second line. With only
  `captured_at` it reads "Captured 10 Dec 2026". (A reviewer was misled by a browser page at phone width
  captioned as a phone, and by today's captures shown under simulated days with no capture date.)
- the step's details say "Screens captured <date>" from the frame's `taken_at`.

Like replay's honesty rule, a frame never shows a value it cannot source. Simulated time is labelled as
such ("Day 16"), never as a real date.

## Storage (Drive, the source of truth)

```
ACE/<opp-or-project>/simulations/<sim-id>/
  simulation.yaml        # identity, period, surfaces, frames, events
  frames/<NN>-<slug>/
    frame.yaml           # as_of (simulated), label, panels[]
    <surface>.png        # desktop capture
    <surface>.phone.png  # 390px capture, where the surface has one
    <surface>.json       # the numbers the panel shows (frozen API output)
```

`simulation.yaml`:

```yaml
id: rutf-followup-4wk
title: RUTF follow-up survey: four weeks of continuous monitoring
period: {start: "week 0", weeks: 4}
surfaces: [records, study, solicitation, connect, phone, monitor, backchecks]
frames:
  - {dir: 00-setup, as_of: "W0 D1", label: "Study drawn, call published"}
  ...
events:
  - {at: "W1 D2", surface: solicitation, text: "4 firms responded", provenance: simulated}
```

`frame.yaml` panels: `{surface, title, provenance, image, phone_image?, data?, links: [{label, url}],
caption}`. Links point at the live object; the frame never depends on the link still being valid.

## Producing a simulation (ACE side)

An ACE skill, `simulation-build`, advances the programme in simulated time and freezes each frame. For
the RUTF study, four weeks:

| Frame | Simulated time | What has happened |
|---|---|---|
| 00 | W0 D1 | Quarter drawn (605 households), call published |
| 01 | W1 D3 | Responses in, scored; award |
| 02 | W2 D1 | Batch 1 issued as Connect work areas; enumerators trained (Learn) |
| 03 | W2 D5 | First visits; first back-check draw |
| 04 | W3 D5 | Visits accumulate; LQAS flags start to resolve |
| 05 | W4 D5 | Month-end: rolling estimates by group, back-check agreement by enumerator |

It needs one thing from Labs that does not exist yet: the monitoring view and the plan page must render
**as of** a date (`?as_of=`), filtering visits and back checks to those on or before it, so earlier
frames are true snapshots rather than today's state relabelled. Simulated visits are generated with
dated timestamps across the period (the followup simulator gains a `dates` spread). Captures are
Playwright screenshots (desktop and 390px) plus the JSON behind each panel.

## Schema v2 (2026-12-09, backward compatible)

Every v2 field is optional; a v1 file reads unchanged. Absent means `null` / empty and the viewer says
"not recorded" — never a guessed default.

```yaml
# simulation.yaml
links:                    # the master registry, grouped
  - {group: Labs, label: "Follow-up study plan 13994", url: "https://…", provenance: synthetic,
     access: "Labs users in program 10242", status: ok, note: "…", checked_at: "…"}
# frame.yaml
taken_at: "2026-12-09T01:23:45Z"          # real time the frame was frozen
numbers: [{label: Visited, value: "106 of 207"}]
changes: [{surface: monitor, text: "…", provenance: simulated}]
panels:
  - surface: monitor      # …v1 fields…
    snapshot: {url: "https://labs…/workflow/<id>/?run=<run-id>", kind: workflow_run, label: "…", taken_at: "…"}
    links: [{label, url, provenance: real|synthetic|simulated, access, status, checked_at}]
    shown_on: browser       # device (the Connect app on a phone/emulator) | browser (incl. Connect Web
                            # at phone width); anything else reads null
    screen: "Connect Web"   # what the screen is, in a few words
    signed_in_as: "ACE Test 5 (test worker)"
    played_by: "ACE played the worker's side; the coach replies are the live AI coach"
manage_links: [{label, url, access, blocked, status, checked_at}]
gallery: [{title, url, kind: page|csv, image | preview, note, blocked, status, checked_at}]
```

Link `status` is what ACE's link checker last found: `ok`, `needs_access`, `login_required`,
`not_found`, `forbidden`, `wrong_page` (opened on a known empty-state/error page), `http_<n>`, `error`.
Each has a chip ("opens", "needs access", "sign-in required", "Not found", "No access", "Wrong page",
"HTTP <n>", "Error"); an unknown value is a neutral chip showing it as written.

The only frozen snapshots are Labs WORKFLOW saved runs (a workflow page opened with `?run=<id>`), so
`snapshot.kind` is `workflow_run`; any other kind is read as no snapshot (Jon, 2026-12-08). Panels for
the call, Connect, apps and phones have no snapshot: they are shown live, linked and labelled. The
viewer's `?frame=&panel=` deep link is navigation, not a snapshot. A panel's numbers come from its data
JSON, or the frame's `numbers`.

**Numbers over time.** Each of a step's `numbers` is shown beside the same label at the most recent
EARLIER step that has it: "was 94 of 207 at Day 8 · +12". A delta is computed only when both values
parse to the same kind of number (percent → "+10 pts", plain, "X of Y" compares X, a currency prefix, a
counted noun); otherwise only the earlier value is shown. The step's "What changed" ends with a
"Changed since <previous step>" list of the numbers whose value changed
(`frontend/src/components/simulation/numbers.ts`).

## Viewing (ace-web): inside the opp workbench

- Route: `/ace/w/<ws>/opps/<opp>/simulations/<sim-id>?frame=<n>&panel=<surface>`. Selecting a frame or
  panel replaces the query (no history spam), so every frame and panel is a link. The old
  `/ace/w/<ws>/simulations/<sim-id>` resolves the opp from the payload and redirects there;
  `/ace/w/<ws>/simulations` (top nav) lists every simulation. The opp page links its simulations (tab
  row, and a Simulations list under the Runs table).
- API: `GET /api/w/{ws}/simulations[?opp=<slug>]`, `GET …/simulations/{id}` (adds
  `opp_display_name` from the opp's ace-web row), `…/frames/{n}`, `…/files/{file_id}` (Drive proxy,
  scoped to the simulation's folder).
- Layout = the Phases workbench with frames for phases. Header: opp, "Simulation", title, period, the
  current simulated time. The scrubber on top (play, step, ← → space, R). LEFT: the frames rail (one tile
  per frame: simulated time + label; the current one's changes as sub-rows, others' as dots). MIDDLE:
  the frame's summary and numbers, then its panels; clicking a panel selects it. RIGHT (StepDrawer
  style): Detail — for the selected panel (default: the frame) its capture line + notes, saved run,
  live links (one line each, a status chip when checked, a short tag when blocked), numbers, and what
  changed since the last frame (events strictly after the previous frame's `as_of` up to this one,
  pinned events staying on their frame, plus the frame's `changes`); All links — the registry by group.
- Phone width (390px): no sideways scroll; the rail becomes a frame picker above the content, the
  details stack below it, and panels show their `.phone.png` capture where there is one.

## Sharing outside the workspace (read-only link)

Off by default: nothing about a simulation is public until a member creates a link. A member with
`content.write` uses the workbench header's Share control → "Create read-only link"
(`POST /api/w/{ws}/simulations/{id}/share?opp=`, idempotent, returns `{url}`); "Turn off link" is
`DELETE` on the same path. Only a simulation stored in ace-web (synced) can be shared (409 otherwise).
The members' detail payload carries `share_url` and `can_share`. The token (`Simulation.share_token`,
≥ 32 url-safe chars, with `shared_at` / `shared_by`) survives a re-sync.

The link opens `/ace/sims/<token>` (PublicLayout, no TopNav, `noindex`): the same workbench, read-only,
with no opp link, Share control or simulation list. Its data is `GET /api/opps/public/simulations/{token}`
(no auth, `X-Robots-Tag: noindex`, cached 60 s and dropped on turn-off): the members' payload with every
capture rewritten to `GET /api/opps/public/simulations/{token}/assets/{name}`, which serves only that
simulation's assets (images redirect to a signed object-storage URL; panel JSON and dev stores
stream), and with no Drive proxy URL, Drive folder id or member-only field. A turned-off, unknown or
malformed token 404s identically. Links into Labs/Connect still need their own access.

## Build order

1. ace-web: storage reader, API, list and viewer pages, tests (backend pytest on a fixture simulation
   folder; frontend vitest for the scrubber and panel grid). Ship and deploy behind the workspace gate.
2. Labs: `?as_of=` on the followup monitor and plan pages; dated simulated visits. Tests that an
   earlier `as_of` hides later visits.
3. ACE: `skills/simulation-build/SKILL.md`, which runs the period forward and writes the folder above.
   Produce `rutf-followup-4wk`.
4. Check the viewer on the real simulation at desktop and 390px, then a DDD walkthrough of the viewer.
