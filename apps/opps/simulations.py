"""Time-based simulations: a programme shown as it looks at points in time.

Spec: docs/specs/2026-12-08-time-based-simulation-design.md

A simulation lives in Drive (the source of truth) beside the opp it plays
forward::

    ACE/<opp>/simulations/<sim-id>/
      simulation.yaml          # identity, period, surfaces, frames, events
      frames/<NN>-<slug>/
        frame.yaml             # as_of (simulated), label, panels[]
        <surface>.png          # desktop capture
        <surface>.phone.png    # 390px capture, where the surface has one
        <surface>.json         # the numbers the panel shows (frozen API output)

Schema v2 (backward compatible; every v2 field is optional and a v1 file
reads unchanged) adds a top-level ``links`` registry, per-frame
``taken_at`` / ``numbers`` / ``changes``, and per-panel ``snapshot`` plus
labelled ``links`` (provenance, access, status). A v2 field that is absent
is ``None`` (or an empty list), never a guessed default.

This module only READS that layout. It never invents a value: a panel with
no provenance label is reported as ``unlabelled`` (the viewer shows that
loudly) rather than defaulted to "real", and a panel whose image file is
missing keeps ``image_url: None`` rather than borrowing another frame's.

Files are served through ``file_bytes``, which only resolves ids found while
listing this simulation's own folder: the listing is the authorization
boundary, the same rule as ``download_artifact_bytes``.
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field

import yaml

log = logging.getLogger(__name__)

SIMULATIONS_FOLDER = "simulations"
SIMULATION_FILE = "simulation.yaml"
FRAMES_FOLDER = "frames"
FRAME_FILE = "frame.yaml"
FOLDER_MIME = "application/vnd.google-apps.folder"

PROVENANCES = ("real", "synthetic", "simulated")
#: Where a panel's screen was shown when it was captured: the Connect app on a phone or
#: emulator (``device``), or a web page in a browser (``browser``; Connect Web at phone
#: width is still a browser). Anything else reads None, never a guess.
SHOWN_ON = ("device", "browser")
UNLABELLED = "unlabelled"
# The only frozen snapshot is a Labs WORKFLOW saved run (a workflow page
# opened with ``?run=<id>``). Calls, Connect, apps and phones are shown live.
SNAPSHOT_KINDS = ("workflow_run",)

_SIM_TIME = re.compile(r"^\s*W(?:eek)?\s*(\d+)\s*(?:,?\s*D(?:ay)?\s*(\d+))?\s*$", re.I)
# A step's time as a plain day number: "Day 8" (day 1 is the first day of the simulation).
_SIM_DAY = re.compile(r"^\s*Day\s*(\d+)\s*$", re.I)
_IMAGE_MIME = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".gif": "image/gif",
    ".json": "application/json",
    ".yaml": "text/yaml",
    ".yml": "text/yaml",
    ".mp4": "video/mp4",
}


class SimulationNotFound(LookupError):
    pass


def sim_day(at: object) -> int | None:
    """Day index of a simulated time label: ``"W2 D3"`` → 17 (week*7 + day).

    ``"W0 D1"`` is day 1. A bare ``"W3"`` is the start of week 3 (day 21).
    Returns None for anything that is not a simulated-time label, so an
    unparseable time never gets placed on the scrubber by guesswork.
    """
    if isinstance(at, int) and not isinstance(at, bool):
        return at
    if not isinstance(at, str):
        return None
    d = _SIM_DAY.match(at)
    if d:
        return int(d.group(1))
    m = _SIM_TIME.match(at)
    if not m:
        return None
    week = int(m.group(1))
    day = int(m.group(2)) if m.group(2) is not None else 0
    return week * 7 + day


def pretty_sim_time(at: object) -> str:
    """A simulated time as the reader sees it: ``"Day 17"``, whether it was written ``"Day 17"``
    or ``"W2 D3"``. Never a real date; the page says once, at the top, that it is a simulation."""
    day = sim_day(at)
    if day is not None:
        return f"Day {day}"
    return "" if at is None else str(at)


def _provenance(value: object) -> str:
    v = str(value or "").strip().lower()
    return v if v in PROVENANCES else UNLABELLED


def _opt_str(value: object) -> str | None:
    """A non-empty string, or None. YAML timestamps arrive as datetimes; keep
    their text rather than dropping them."""
    if value is None or isinstance(value, (dict, list)):
        return None
    text = str(value).strip()
    return text or None


def _shown_on(value: object) -> str | None:
    v = str(value or "").strip().lower()
    return v if v in SHOWN_ON else None


def _link(raw: object, *, with_group: bool = False) -> dict | None:
    """One link, v1 (``{label, url}``) or v2 (plus provenance, access, status,
    note, checked_at). A v1 link has no provenance and reads ``unlabelled``."""
    if not isinstance(raw, dict) or not raw.get("url"):
        return None
    out = {
        "label": str(raw.get("label") or raw["url"]),
        "url": str(raw["url"]),
        "provenance": _provenance(raw.get("provenance")),
        "access": _opt_str(raw.get("access")),
        "status": _opt_str(raw.get("status")),
        "note": _opt_str(raw.get("note")),
        "checked_at": _opt_str(raw.get("checked_at")),
        # A short tag shown only when the reader can NOT open it ("needs an HQ login").
        "blocked": _opt_str(raw.get("blocked")),
    }
    if with_group:
        out["group"] = _opt_str(raw.get("group"))
    return out


def _links(raw: object, *, with_group: bool = False) -> list[dict]:
    if not isinstance(raw, list):
        return []
    return [x for x in (_link(r, with_group=with_group) for r in raw) if x is not None]


def _numbers(raw: object) -> list[dict]:
    """``[{label, value}]``; a row without a label is dropped, a missing value
    stays None (the viewer says "not recorded")."""
    if not isinstance(raw, list):
        return []
    out = []
    for n in raw:
        if isinstance(n, dict) and _opt_str(n.get("label")):
            v = n.get("value")
            out.append({"label": str(n["label"]),
                        "value": None if v is None else str(v)})
    return out


def _snapshot(raw: object) -> dict | None:
    """A panel's frozen snapshot. The only kind is ``workflow_run``: a Labs
    workflow saved run, opened with ``?run=<id>``. Any other (or no) kind is
    not a snapshot and reads None; a missing url / label / taken_at stays
    None rather than being supplied."""
    if not isinstance(raw, dict):
        return None
    kind = (_opt_str(raw.get("kind")) or "").lower()
    if kind not in SNAPSHOT_KINDS:
        return None
    return {
        "url": _opt_str(raw.get("url")),
        "kind": kind,
        "label": _opt_str(raw.get("label")),
        "taken_at": _opt_str(raw.get("taken_at")),
    }


def _manage_links(raw: object) -> list[dict]:
    """``[{label, url, access}]``: where a person does or watches this step's work (Connect's
    work-area, assignment and visits pages; the Labs monitor run). Only http(s) links with a
    label."""
    if not isinstance(raw, list):
        return []
    out = []
    for link in raw:
        if not isinstance(link, dict):
            continue
        label, url = _opt_str(link.get("label")), _opt_str(link.get("url"))
        if label and url and url.startswith(("https://", "http://")):
            out.append({"label": label, "url": url, "access": _opt_str(link.get("access")) or "",
                        "blocked": _opt_str(link.get("blocked")),
                        # How the link checker last found it to open, and when.
                        "status": _opt_str(link.get("status")),
                        "checked_at": _opt_str(link.get("checked_at"))})
    return out


GALLERY_KINDS = ("page", "csv")
#: A CSV preview is a glimpse, never the file: at most this many rows and columns reach the viewer.
PREVIEW_MAX_ROWS = 12
PREVIEW_MAX_COLS = 12


def _preview(raw: object) -> dict | None:
    """A download's first rows: ``{columns, rows, total_rows, note}``, bounded."""
    if not isinstance(raw, dict):
        return None
    cols = [str(c) for c in (raw.get("columns") or [])][:PREVIEW_MAX_COLS]
    rows = []
    for r in (raw.get("rows") or [])[:PREVIEW_MAX_ROWS]:
        if isinstance(r, list):
            rows.append(["" if v is None else str(v) for v in r[: len(cols)]])
    total = raw.get("total_rows")
    return {
        "columns": cols,
        "rows": rows,
        "total_rows": int(total) if isinstance(total, int) else len(rows),
        "note": str(raw.get("note") or ""),
    }


def _gallery(raw: object, files_by_name: dict, file_url) -> list[dict]:
    """Every page a reviewer might click into from the step, captured when the simulation reached
    it: ``{title, url, kind: page|csv, image_url, preview, note, blocked}``. A page carries a
    screenshot (``image``, a file in the frame folder); a download carries a ``preview`` of its
    first rows instead."""
    if not isinstance(raw, list):
        return []
    out = []
    for g in raw:
        if not isinstance(g, dict) or not _opt_str(g.get("title")):
            continue
        kind = str(g.get("kind") or "page").lower()
        if kind not in GALLERY_KINDS:
            continue
        name = _opt_str(g.get("image"))
        f = files_by_name.get(name) if name else None
        url = _opt_str(g.get("url"))
        out.append({
            "title": str(g["title"]),
            "url": url if url and url.startswith(("https://", "http://")) else None,
            "kind": kind,
            "image_url": file_url(f.id) if f is not None else None,
            "preview": _preview(g.get("preview")) if kind == "csv" else None,
            "note": str(g.get("note") or ""),
            "blocked": _opt_str(g.get("blocked")),
            "status": _opt_str(g.get("status")),
            "checked_at": _opt_str(g.get("checked_at")),
        })
    return out


def _changes(raw: object) -> list[dict]:
    if not isinstance(raw, list):
        return []
    out = []
    for c in raw:
        if isinstance(c, dict) and _opt_str(c.get("text")):
            out.append({"surface": str(c.get("surface") or ""),
                        "text": str(c["text"]),
                        "provenance": _provenance(c.get("provenance"))})
    return out


def _yaml(text: str | bytes | None) -> dict:
    if text is None:
        return {}
    if isinstance(text, bytes):
        text = text.decode("utf-8", errors="replace")
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError:
        log.warning("simulation: unreadable YAML", exc_info=True)
        return {}
    return data if isinstance(data, dict) else {}


def _is_folder(f) -> bool:
    return getattr(f, "mime_type", "") == FOLDER_MIME


def _read_text(drive, f) -> str | None:
    try:
        body = drive.get_content(f.id, f.mime_type).content
    except Exception:  # noqa: BLE001 — one unreadable file costs one row
        log.warning("simulation: could not read %s", getattr(f, "id", "?"), exc_info=True)
        return None
    return body.decode("utf-8", errors="replace") if isinstance(body, bytes) else body


@dataclass
class SimFolder:
    """Where one simulation lives, and every file id found under it."""

    opp_slug: str
    sim_id: str
    folder_id: str
    yaml_file: object | None
    frame_folders: list = field(default_factory=list)  # [(DriveFile folder, [children])]
    file_ids: set[str] = field(default_factory=set)


def _simulations_folders(drive, ace_root_id: str,
                         opp: str | None = None) -> list[tuple[str, object]]:
    """[(opp_slug, simulations-folder)] for every opp under the ACE root (or
    just ``opp``'s, when given)."""
    opp_folders = [f for f in drive.list_files(ace_root_id)
                   if _is_folder(f) and (opp is None or f.name == opp)]
    if not opp_folders:
        return []
    finder = getattr(drive, "find_in_folders", None)
    out: list[tuple[str, object]] = []
    if finder is not None:
        found = finder([f.id for f in opp_folders], SIMULATIONS_FOLDER)
        for opp in opp_folders:
            hit = found.get(opp.id)
            if hit is not None and _is_folder(hit):
                out.append((opp.name, hit))
        return out
    for opp in opp_folders:
        for f in drive.list_files(opp.id):
            if f.name == SIMULATIONS_FOLDER and _is_folder(f):
                out.append((opp.name, f))
    return out


def _sim_folders(drive, ace_root_id: str, opp: str | None = None) -> list[SimFolder]:
    sims: list[SimFolder] = []
    for opp_slug, sims_folder in _simulations_folders(drive, ace_root_id, opp):
        for f in drive.list_files(sims_folder.id):
            if not _is_folder(f):
                continue
            sims.append(SimFolder(opp_slug=opp_slug, sim_id=f.name, folder_id=f.id,
                                  yaml_file=None))
    return sims


def _fill(drive, sim: SimFolder) -> SimFolder:
    """List the simulation's folder and its frames (the authorization set)."""
    children = drive.list_files(sim.folder_id)
    frames_folder = None
    for f in children:
        sim.file_ids.add(f.id)
        if f.name == SIMULATION_FILE:
            sim.yaml_file = f
        elif f.name == FRAMES_FOLDER and _is_folder(f):
            frames_folder = f
    if frames_folder is not None:
        for ff in sorted(drive.list_files(frames_folder.id), key=lambda x: x.name):
            if not _is_folder(ff):
                continue
            kids = drive.list_files(ff.id)
            sim.file_ids.update(k.id for k in kids)
            sim.frame_folders.append((ff, kids))
    return sim


def _summary(sim: SimFolder, doc: dict) -> dict:
    period = doc.get("period") if isinstance(doc.get("period"), dict) else {}
    frames = doc.get("frames") if isinstance(doc.get("frames"), list) else []
    return {
        "id": sim.sim_id,
        "opp": sim.opp_slug,
        "title": str(doc.get("title") or sim.sim_id),
        "summary": str(doc.get("summary") or ""),
        # One line at the top of the viewer saying the whole thing is a simulation.
        "banner": str(doc.get("banner") or ""),
        "period": {"start": str(period.get("start") or ""),
                   "weeks": period.get("weeks") if isinstance(period.get("weeks"), int) else None},
        "surfaces": [str(s) for s in (doc.get("surfaces") or []) if s],
        "frame_count": len(frames) or len(sim.frame_folders),
        "updated_at": getattr(sim.yaml_file, "modified_time", None),
    }


def list_simulations(drive, ace_root_id: str, opp: str | None = None) -> list[dict]:
    """Every simulation under the workspace's ACE root (or one opp's), newest
    first."""
    out: list[dict] = []
    for sim in _sim_folders(drive, ace_root_id, opp):
        children = drive.list_files(sim.folder_id)
        sim.yaml_file = next((c for c in children if c.name == SIMULATION_FILE), None)
        if sim.yaml_file is None:
            continue  # a half-written folder is not a simulation yet
        out.append(_summary(sim, _yaml(_read_text(drive, sim.yaml_file))))
    out.sort(key=lambda s: s.get("updated_at") or "", reverse=True)
    return out


def find_simulation(drive, ace_root_id: str, sim_id: str, opp: str | None = None) -> SimFolder:
    matches = [s for s in _sim_folders(drive, ace_root_id, opp) if s.sim_id == sim_id]
    if not matches:
        raise SimulationNotFound(sim_id)
    if len(matches) > 1:
        log.warning("simulation id %s exists under several opps: %s", sim_id,
                    [m.opp_slug for m in matches])
    return _fill(drive, matches[0])


def _panel(raw: dict, files_by_name: dict, file_url) -> dict:
    surface = str(raw.get("surface") or "")

    def _url(name_key: str, default_name: str | None) -> str | None:
        name = raw.get(name_key) or default_name
        f = files_by_name.get(name) if name else None
        return file_url(f.id) if f is not None else None

    return {
        "surface": surface,
        "title": str(raw.get("title") or surface),
        "provenance": _provenance(raw.get("provenance")),
        "provenance_note": str(raw.get("provenance_note") or ""),
        # Provenance in words: what the page is and where its data came from, e.g.
        # "Real Labs page · simulated data (ACE generated the firm responses)".
        "source": str(raw.get("source") or ""),
        "image_url": _url("image", f"{surface}.png" if surface else None),
        "phone_image_url": _url("phone_image", f"{surface}.phone.png" if surface else None),
        "data_url": _url("data", f"{surface}.json" if surface else None),
        "links": _links(raw.get("links")),
        "snapshot": _snapshot(raw.get("snapshot")),
        "caption": str(raw.get("caption") or ""),
        "captured_at": str(raw.get("captured_at") or ""),
        "capture_note": str(raw.get("capture_note") or ""),
        "highlights": [str(h) for h in (raw.get("highlights") or []) if h],
        # What the screen is and how it was captured, so a reader never mistakes a browser
        # page at phone width for a phone, or today's capture for the simulated day.
        "shown_on": _shown_on(raw.get("shown_on")),
        "screen": _opt_str(raw.get("screen")),
        "signed_in_as": _opt_str(raw.get("signed_in_as")),
        "played_by": _opt_str(raw.get("played_by")),
    }


def build_simulation(drive, sim: SimFolder, file_url) -> dict:
    """The full viewer payload: identity, frames (with panels), events.

    ``file_url(file_id) -> str`` builds the proxied URL for a file id.
    """
    doc = _yaml(_read_text(drive, sim.yaml_file)) if sim.yaml_file else {}
    if not doc:
        raise SimulationNotFound(sim.sim_id)
    payload = _summary(sim, doc)

    declared = [f for f in (doc.get("frames") or []) if isinstance(f, dict)]
    declared_by_dir = {str(f.get("dir")): f for f in declared if f.get("dir")}
    folders_by_name = {ff.name: (ff, kids) for ff, kids in sim.frame_folders}
    order = [str(f.get("dir")) for f in declared if f.get("dir")] or sorted(folders_by_name)

    frames: list[dict] = []
    for idx, dir_name in enumerate(order):
        meta = declared_by_dir.get(dir_name, {})
        folder, kids = folders_by_name.get(dir_name, (None, []))
        files_by_name = {k.name: k for k in kids}
        frame_doc = {}
        if FRAME_FILE in files_by_name:
            frame_doc = _yaml(_read_text(drive, files_by_name[FRAME_FILE]))
        as_of = frame_doc.get("as_of") or meta.get("as_of") or ""
        panels = [
            _panel(p, files_by_name, file_url)
            for p in (frame_doc.get("panels") or [])
            if isinstance(p, dict)
        ]
        frames.append({
            "index": idx,
            "dir": dir_name,
            "as_of": str(as_of),
            "as_of_label": pretty_sim_time(as_of),
            "day": sim_day(as_of),
            "label": str(frame_doc.get("label") or meta.get("label") or dir_name),
            "summary": str(frame_doc.get("summary") or meta.get("summary") or ""),
            # The one provenance line a step may carry: what genuinely ran through a real
            # system ("Ran for real on 5 Dec: ..."). Absent for a step with nothing real.
            "ran_for_real": str(frame_doc.get("ran_for_real") or ""),
            # Where a person does or watches the step's work, shown at the top of the step.
            "manage_links": _manage_links(frame_doc.get("manage_links")),
            # The pages a reviewer might click into from the step, each captured at the step.
            "gallery": _gallery(frame_doc.get("gallery"), files_by_name, file_url),
            "taken_at": _opt_str(frame_doc.get("taken_at")),
            "numbers": _numbers(frame_doc.get("numbers")),
            "changes": _changes(frame_doc.get("changes")),
            "panels": panels,
            "missing": folder is None,
        })

    events = []
    for i, ev in enumerate(doc.get("events") or []):
        if not isinstance(ev, dict) or not ev.get("text"):
            continue
        events.append({
            "seq": i,
            "at": str(ev.get("at") or ""),
            "at_label": pretty_sim_time(ev.get("at")),
            "day": sim_day(ev.get("at")),
            "surface": str(ev.get("surface") or ""),
            "text": str(ev["text"]),
            "provenance": _provenance(ev.get("provenance")),
            "frame": str(ev.get("frame") or ""),
        })
    _assign_events(frames, events)

    payload["frames"] = frames
    payload["events"] = events
    payload["links"] = _links(doc.get("links"), with_group=True)
    payload["period_days"] = _period_days(payload, frames, events)
    surfaces = list(payload["surfaces"])
    for fr in frames:
        for p in fr["panels"]:
            if p["surface"] and p["surface"] not in surfaces:
                surfaces.append(p["surface"])
    payload["surfaces"] = surfaces
    return payload


def _assign_events(frames: list[dict], events: list[dict]) -> None:
    """Each event lands on the first frame at or after it ("what changed since
    the previous frame"). An explicit ``frame: <dir>`` wins; an event with no
    placeable time and no frame is left unassigned (``frame_index: None``)."""
    by_dir = {f["dir"]: f["index"] for f in frames}
    for ev in events:
        ev["frame_index"] = None
        if ev["frame"] and ev["frame"] in by_dir:
            ev["frame_index"] = by_dir[ev["frame"]]
            continue
        if ev["day"] is None:
            continue
        for fr in frames:
            if fr["day"] is not None and ev["day"] <= fr["day"]:
                ev["frame_index"] = fr["index"]
                break
    for fr in frames:
        fr["event_seqs"] = [e["seq"] for e in events if e["frame_index"] == fr["index"]]


def _period_days(payload: dict, frames: list[dict], events: list[dict]) -> int:
    weeks = (payload.get("period") or {}).get("weeks")
    days = [d for d in [f["day"] for f in frames] + [e["day"] for e in events] if d is not None]
    span = max(days) if days else 0
    if isinstance(weeks, int) and weeks > 0:
        span = max(span, weeks * 7 + 7)
    return max(span, 1)


def file_bytes(drive, sim: SimFolder, file_id: str) -> tuple[bytes, str, str]:
    """(bytes, content type, name) for a file inside this simulation only."""
    if file_id not in sim.file_ids:
        raise SimulationNotFound(file_id)
    meta = drive.get_file(file_id)
    name = getattr(meta, "name", "") or ""
    ext = name[name.rfind("."):].lower() if "." in name else ""
    ctype = _IMAGE_MIME.get(ext) or getattr(meta, "mime_type", "") or "application/octet-stream"
    if ext in (".json", ".yaml", ".yml"):
        body = _read_text(drive, meta) or ""
        return body.encode("utf-8"), ctype, name
    return drive.get_binary(file_id), ctype, name
