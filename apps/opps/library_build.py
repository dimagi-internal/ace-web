"""What a run was built from: the PovGrad library program behind an opp's inputs.

When someone presses **Start a build run** on the Program design tab,
``library_run.write_library_inputs`` writes the library's documents into
``ACE/<opp>/inputs/`` — one of them the machine-readable program
(``kind=program-json``, a ``povgrad-program/1`` JSON file) — and moves the
previous set into ``inputs/superseded/``. This module reads those program
files back and answers two questions for the people designing the program:

* **What will the next run read?** The current (non-superseded) program file.
* **What was run X built from?** The newest program file written no later
  than the run started (a run id is its UTC start, ``YYYYMMDD-HHMM``), with
  a few minutes' grace because the docs are written just before the run
  folder is.

Everything below ``find_program_files`` is pure (parsing, picking,
summarising) so it is unit-tested without Drive. The endpoint is
``GET /api/w/{ws}/opps/{slug}/library-build`` in ``api.py``.
"""
from __future__ import annotations

import datetime as dt
import json
import logging
import re
from dataclasses import dataclass

from apps.opps.library_run import INPUTS_FOLDER, LIBRARY_SOURCE, SUPERSEDED_FOLDER
from apps.opps.sync import _find_child_folder

log = logging.getLogger(__name__)

#: ``appProperties.kind`` of the machine-readable program file.
PROGRAM_JSON_KIND = "program-json"
#: The docs are written a moment before ACE creates the run folder (the live
#: run ``20261214-1730`` had its program written at 17:29:26Z), and a run id
#: is truncated to the minute — so a file up to this long after the run's
#: start still belongs to it.
RUN_START_GRACE = dt.timedelta(minutes=3)

#: The library's four phases, in the order a program runs them.
PHASE_LABELS = {
    "find": "Find",
    "support": "Support",
    "track": "Track",
    "oversee": "Oversee",
}

_RUN_ID_RE = re.compile(r"^(\d{8})-(\d{4})")
_NUMBER_RE = re.compile(r"^-?\d+(?:[.,]\d+)?$")


@dataclass(frozen=True)
class ProgramFile:
    """One ``program-json`` file found under the opp's inputs."""

    id: str
    name: str
    modified_time: str | None
    web_view_link: str
    superseded: bool
    #: Drive createdTime. The file is written once and never edited, so this
    #: is when the build wrote it. modifiedTime is NOT: moving a file into
    #: superseded/ bumps it (live: the copy superseded at 17:29:30 outranked
    #: the 17:29:26 current one for run 20261214-1730).
    created_time: str | None = None

    @property
    def written_time(self) -> str | None:
        return self.created_time or self.modified_time

    @property
    def written_at(self) -> dt.datetime | None:
        return parse_iso(self.written_time)


# --- pure helpers ------------------------------------------------------------


def parse_iso(value: str | None) -> dt.datetime | None:
    """An aware UTC datetime from Drive's ``modifiedTime`` (or any ISO-8601)."""
    if not value:
        return None
    try:
        parsed = dt.datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=dt.UTC)
    return parsed.astimezone(dt.UTC)


def run_start_from_id(run_id: str) -> dt.datetime | None:
    """``20261214-1730`` → 2026-12-14T17:30Z. A run id IS its UTC start
    (the API's ``started_at`` is not reliable: it showed 18:22 for that run)."""
    m = _RUN_ID_RE.match(run_id or "")
    if not m:
        return None
    try:
        return dt.datetime.strptime(m.group(1) + m.group(2), "%Y%m%d%H%M").replace(
            tzinfo=dt.UTC)
    except ValueError:
        return None


def is_program_file(name: str, mime_type: str) -> bool:
    """The library writes its program as the only JSON file in a set."""
    return mime_type == "application/json" or name.lower().endswith(".json")


def pick_current(files: list[ProgramFile]) -> ProgramFile | None:
    """The program file the next run reads: the newest NON-superseded one."""
    current = [f for f in files if not f.superseded]
    return _newest(current)


def pick_for_run(files: list[ProgramFile], run_start: dt.datetime) -> ProgramFile | None:
    """The newest program file written by ``run_start`` + grace, wherever it
    lives now (a later build moves it into ``superseded/``)."""
    cutoff = run_start + RUN_START_GRACE
    eligible = [f for f in files if f.written_at is not None and f.written_at <= cutoff]
    return _newest(eligible)


def _newest(files: list[ProgramFile]) -> ProgramFile | None:
    if not files:
        return None
    floor = dt.datetime.min.replace(tzinfo=dt.UTC)
    return max(files, key=lambda f: (f.written_at or floor, not f.superseded))


def library_program_url(library_url: str, program_key: str) -> str:
    """The library's page for one program, derived from the programs-list URL
    (``…/apps/povgrad-library/programs`` → ``…/program?program=<key>``)."""
    if not library_url or not program_key:
        return library_url or ""
    from urllib.parse import quote

    base = library_url.rstrip("/")
    if base.endswith("/programs"):
        base = base[: -len("/programs")]
    return f"{base}/program?program={quote(program_key, safe='')}"


def _clean_text(choice: dict) -> str:
    text = str(choice.get("text") if choice.get("text") is not None else "").strip()
    text = text.rstrip(";").strip()
    if not text:
        value = choice.get("value")
        if isinstance(value, bool):
            text = "on" if value else "off"
        elif value is not None:
            text = str(value)
    unit = str(choice.get("unit") or "").strip()
    if unit and _NUMBER_RE.match(text):
        text = f"{text} {unit}"
    return text


def summarise_program(data: dict) -> dict:
    """The compact, plain-words view of a ``povgrad-program/1`` file.

    Raises ``ValueError`` when the file is not a library program.
    """
    if not isinstance(data, dict) or not str(data.get("format", "")).startswith(
        "povgrad-program/"
    ):
        raise ValueError("not a povgrad-program file")
    program = data.get("program") or {}
    components = [c for c in data.get("components") or [] if isinstance(c, dict)]

    phases: dict[str, dict] = {}
    for key, label in PHASE_LABELS.items():
        phases[key] = {"key": key, "label": label, "components": []}
    settings_set = 0
    names_by_key: dict[str, str] = {}
    for comp in components:
        phase = str(comp.get("phase") or "other")
        if phase not in phases:
            phases[phase] = {"key": phase, "label": phase.replace("-", " ").capitalize(),
                             "components": []}
        variant = comp.get("variant") if isinstance(comp.get("variant"), dict) else None
        settings = []
        for choice in comp.get("choices") or []:
            if not isinstance(choice, dict):
                continue
            is_set = bool(choice.get("set"))
            settings.append({
                "label": str(choice.get("label") or "").strip(),
                "text": _clean_text(choice) if is_set else "",
                "set": is_set,
            })
            settings_set += int(is_set)
        name = str(comp.get("name") or comp.get("key") or "").strip()
        names_by_key[str(comp.get("key") or "")] = name
        phases[phase]["components"].append({
            "name": name,
            "enabled": bool(comp.get("enabled")),
            "variant": (str(variant.get("name") or "").strip() or None) if variant else None,
            "settings": settings,
        })

    undecided = [u for u in data.get("undecided") or [] if isinstance(u, dict)]
    open_questions = [
        {
            "title": str(u.get("title") or "").strip(),
            "components": [names_by_key.get(k, k) for k in u.get("components") or []],
        }
        for u in undecided
        if u.get("kind") == "open-question"
    ]
    return {
        "program": {
            "key": str(program.get("key") or ""),
            "name": str(program.get("name") or ""),
            "version": str(program.get("version") or ""),
            "status": str(program.get("status") or ""),
            "replaces": str(program.get("replaces") or "") or None,
        },
        "library_version": str(data.get("library_version") or ""),
        "phases": [p for p in phases.values() if p["components"]],
        "open_questions": open_questions,
        "counts": {
            "components_on": sum(1 for c in components if c.get("enabled")),
            "components_total": len(components),
            "settings_set": settings_set,
            "open_questions": len(open_questions),
        },
    }


def not_found(run_id: str | None, reason: str) -> dict:
    return {"found": False, "run_id": run_id, "reason": reason}


def build_payload(
    file: ProgramFile,
    summary: dict,
    *,
    run_id: str | None,
    library_url: str,
) -> dict:
    """The endpoint's ``found`` answer for one program file."""
    return {
        "found": True,
        "run_id": run_id,
        "reason": None,
        "superseded": file.superseded,
        "generated_at": file.written_time,
        "library_program_url": library_program_url(library_url, summary["program"]["key"]),
        "file": {"id": file.id, "name": file.name, "url": file.web_view_link},
        **summary,
    }


# --- Drive ------------------------------------------------------------------


def find_program_files(drive, *, ace_root_folder_id: str, opp_slug: str) -> list[ProgramFile]:
    """Every library ``program-json`` file in ``inputs/`` and
    ``inputs/superseded/``. Raises ``FileNotFoundError`` when the opp has no
    Drive folder; an opp with no ``inputs/`` yet has no program files."""
    opp_folder = _find_child_folder(drive.list_files(ace_root_folder_id), opp_slug)
    if opp_folder is None:
        raise FileNotFoundError(opp_slug)
    inputs = _find_child_folder(drive.list_files(opp_folder.id), INPUTS_FOLDER)
    if inputs is None:
        return []
    out = _tagged_program_files(drive, inputs.id, superseded=False)
    old = _find_child_folder(drive.list_files(inputs.id), SUPERSEDED_FOLDER)
    if old is not None:
        out.extend(_tagged_program_files(drive, old.id, superseded=True))
    return out


def _tagged_program_files(drive, folder_id: str, *, superseded: bool) -> list[ProgramFile]:
    # ``list_files_with_app_property`` does not return appProperties, so the
    # kind is told apart by mime/name: the library writes exactly one JSON
    # file (the program) per set; the rest are Google Docs.
    return [
        ProgramFile(
            id=f.id,
            name=f.name,
            modified_time=f.modified_time,
            created_time=getattr(f, "created_time", None),
            web_view_link=f.web_view_link,
            superseded=superseded,
        )
        for f in drive.list_files_with_app_property(folder_id, "source", LIBRARY_SOURCE)
        if is_program_file(f.name, f.mime_type)
    ]


def read_program(drive, file: ProgramFile) -> dict:
    """Read and summarise one program file. Raises ``ValueError`` when the
    file is not readable as a library program."""
    body = drive.get_content(file.id, "application/json").content
    try:
        data = json.loads(body)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{file.name} is not valid JSON") from exc
    return summarise_program(data)


def run_started_at(drive, *, ace_root_folder_id: str, opp_slug: str, run_id: str):
    """Fallback for a run id that is not a timestamp: ``started_at`` from the
    run's ``run_state.yaml``. None when it cannot be read."""
    import yaml

    from apps.opps.sync import _find_child

    try:
        opp = _find_child_folder(drive.list_files(ace_root_folder_id), opp_slug)
        runs = opp and _find_child_folder(drive.list_files(opp.id), "runs")
        run = runs and _find_child_folder(drive.list_files(runs.id), run_id)
        state = run and _find_child(drive.list_files(run.id), "run_state.yaml")
        if not state:
            return None
        data = yaml.safe_load(drive.get_content(state.id, state.mime_type).content) or {}
    except Exception:  # noqa: BLE001 — a fallback; the caller says "not found"
        log.warning("library_build: could not read run_state for %s/%s", opp_slug, run_id,
                    exc_info=True)
        return None
    value = data.get("started_at") if isinstance(data, dict) else None
    if isinstance(value, dt.datetime):
        return value if value.tzinfo else value.replace(tzinfo=dt.UTC)
    return parse_iso(str(value)) if value else None
