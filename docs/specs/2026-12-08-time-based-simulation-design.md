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

Every panel carries a provenance label, and the viewer shows it: **real** (captured from a live system
at that state), **synthetic** (real systems, generated data, e.g. the clone of opp 2230), or
**simulated** (produced by a simulator, e.g. firm responses or survey answers). Like replay's honesty
rule, a frame never shows a value it cannot source from a frozen snapshot. Simulated time is labelled as
such ("Week 2, day 3 (simulated)"), never as a real date.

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
    links: [{label, url, provenance: real|synthetic|simulated, access, status: ok|needs_access|login_required, checked_at}]
```

The only frozen snapshots are Labs WORKFLOW saved runs (a workflow page opened with `?run=<id>`), so
`snapshot.kind` is `workflow_run`; any other kind is read as no snapshot (Jon, 2026-12-08). Panels for
the call, Connect, apps and phones have no snapshot: they are shown live, linked and labelled. The
viewer's `?frame=&panel=` deep link is navigation, not a snapshot. A panel's numbers come from its data
JSON. A v1 link has no provenance and is badged "no label" (`unlabelled`).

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
  style): Detail — for the selected panel (default: the frame) provenance + notes, frozen run (or "shown live"),
  captured files, live links (each with provenance badge, access note, status), numbers, and what
  changed since the last frame (events strictly after the previous frame's `as_of` up to this one,
  pinned events staying on their frame, plus the frame's `changes`); All links — the registry by group.
- Phone width (390px): no sideways scroll; the rail becomes a frame picker above the content, the
  details stack below it, and panels show their `.phone.png` capture where there is one.

## Build order

1. ace-web: storage reader, API, list and viewer pages, tests (backend pytest on a fixture simulation
   folder; frontend vitest for the scrubber and panel grid). Ship and deploy behind the workspace gate.
2. Labs: `?as_of=` on the followup monitor and plan pages; dated simulated visits. Tests that an
   earlier `as_of` hides later visits.
3. ACE: `skills/simulation-build/SKILL.md`, which runs the period forward and writes the folder above.
   Produce `rutf-followup-4wk`.
4. Check the viewer on the real simulation at desktop and 390px, then a DDD walkthrough of the viewer.
