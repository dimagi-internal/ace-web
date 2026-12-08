# Time-based simulations: a programme shown as it looks at each point in time

Status: design. Asked for by Jon Jackson (email, 2026-12-08): "similar to concepts in ACE and canopy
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

## Viewing (ace-web)

- Routes: `/ace/w/<ws>/simulations` (list) and `/ace/w/<ws>/simulations/<sim-id>` (viewer), plus a
  link from the opp/project page. API: `GET /api/w/{ws}/simulations`, `GET …/simulations/{id}` (the
  simulation and frame index), `GET …/simulations/{id}/frames/{n}` (panels with image URLs served
  through ace-web's Drive proxy).
- The viewer: a **timeline scrubber** across the period with a tick per frame and per event (reusing
  replay's `ReplayBar`/cursor patterns: play, pause, step, keyboard); a **surface grid** showing every
  panel for the current frame, each with its provenance badge, caption and live link; a **"what changed"**
  strip listing the events since the previous frame; a phone column that shows the `.phone.png`
  captures when present; and a toggle to follow one surface across all frames.
- Phone-width layout: the scrubber stays on top, panels stack, images scale; no sideways scroll.
- Data is read from Drive and cached like opp snapshots (keyed on file ids; bump `_KEY_VERSION`).

## Build order

1. ace-web: storage reader, API, list and viewer pages, tests (backend pytest on a fixture simulation
   folder; frontend vitest for the scrubber and panel grid). Ship and deploy behind the workspace gate.
2. Labs: `?as_of=` on the followup monitor and plan pages; dated simulated visits. Tests that an
   earlier `as_of` hides later visits.
3. ACE: `skills/simulation-build/SKILL.md`, which runs the period forward and writes the folder above.
   Produce `rutf-followup-4wk`.
4. Check the viewer on the real simulation at desktop and 390px, then a DDD walkthrough of the viewer.
