# Simulations in ace-web's own storage

Status: shipped 2026-12-09 (CON-597). Extends `2026-12-08-time-based-simulation-design.md`.

## Why

Jon, 2026-12-09: "The Simulation feels pretty slow to load, is this using gdrive as the back-end?"
Measured as ace on `rutf-followup-4wk` (19 steps, 54 captures): the API took **15.7 s cold**
(0.27 s warm from Redis), because every view listed each step folder and read each YAML from
Drive; every capture was then proxied from Drive at **0.8-1.3 s each**.

## What

- **Postgres** (`apps/opps/models.py`): `Simulation` (identity, title, the viewer payload minus
  steps), `SimulationStep` (one row per step: time, label, panels, gallery, links, numbers,
  changes), `SimulationAsset` (one row per Drive capture: content-addressed object key, type,
  size, Drive file id + modified time).
- **Object storage**: captures are copied once to the labs media bucket under
  `media/ace-web/simulations/<sha256><ext>` with `Cache-Control: public, max-age=31536000,
  immutable`. The labs ECS task role (ace-web's too) already holds Get/Put on `media/*`
  (connect-labs `infra/labs-media.yml`), so no infra change. The bucket is private: images go
  to the browser as presigned GETs (1 h), cached server-side for 10 min so a reload reuses the
  same URL and hits the browser cache. Panel JSON is `fetch()`ed by the viewer, so it is served
  same-origin through `/assets/<name>` (no bucket CORS needed).
- **Sync**: `POST /api/w/<ws>/simulations/<sim>/sync[?opp=]` (needs `content.write`) copies the
  Drive folder in, idempotently, skipping captures whose Drive modified time is unchanged.
  ACE's `simulation-capture` calls it after every capture.
- **Read**: a synced simulation is read from Postgres only (no Drive call); one never synced
  still reads from Drive. The list reads Postgres, and only falls back to Drive when nothing
  in that scope has been synced. Payloads carry `storage: "ace-web" | "drive"`.

## Drive

Drive stays the authoring export ACE writes (the build pipeline reads and rewrites it while
capturing); ace-web never reads it on view once a simulation is synced.
