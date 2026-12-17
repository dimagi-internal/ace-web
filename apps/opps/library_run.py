"""Start an ACE run from the PovGrad content library (the opp's Program design tab).

The library is a canopy workspace app (``connect`` / ``povgrad-library``)
framed on the opp page. When someone presses **Start a build run** there, the
page emits a ``start-run`` host event carrying the generated documents (PDD,
common build document, summary, Learn text, curricula), and the ace-web page
forwards it to ``POST /api/w/{ws}/opps/{slug}/actions/run``. This module is
that endpoint's work:

1. write each document into ``ACE/<opp>/inputs/`` as a Google Doc, tagged
   with Drive ``appProperties`` (``source=povgrad-library``) so the next start
   can find it again, and copy each instrument source file the payload names
   (``source_files``: the published workbook a ``[FIXED]`` instrument is
   digitised from) from the library's Drive folder, tagged the same way;
2. move the docs an EARLIER start wrote into ``inputs/superseded/``, so the
   run reads exactly one generation of library output;
3. create the run Session with ``/ace:run {ws}/{slug}`` (a fresh run, which
   reads the opp's ``inputs/``) and a pending assistant turn.

The host event carries no authority (spec § 2): who may start the run, and
which library program the opp is bound to, are decided here.

Spec: ace ``docs/superpowers/specs/2026-12-10-povgrad-library-app-and-ace-web-embed.md`` § 4.
"""
from __future__ import annotations

import datetime as dt
import logging
from dataclasses import dataclass, field

from apps.opps.sync import _find_child_folder

log = logging.getLogger(__name__)

#: ``appProperties.source`` on every Doc this module writes.
LIBRARY_SOURCE = "povgrad-library"
INPUTS_FOLDER = "inputs"
SUPERSEDED_FOLDER = "superseded"
#: How long a repeated ``idempotency_key`` returns the first result.
IDEMPOTENCY_TTL_SECONDS = 10 * 60
#: A second start on the same opp within this window is refused unless the
#: person confirms it (``force``): a reload mints a new idempotency key, so
#: the key alone cannot stop a reload-and-click from starting a second run
#: and superseding the first run's inputs (ace-web#991).
RECENT_RUN_WINDOW_SECONDS = 30 * 60
#: Title prefix of a library-started run session (``create_run_session``).
RUN_SESSION_TITLE_PREFIX = "library run:"


class LibraryRunError(Exception):
    """A refusal with a plain sentence for the person who pressed the button."""

    def __init__(self, status: int, message: str, code: str, extras: dict | None = None):
        self.status, self.message, self.code = status, message, code
        self.extras = dict(extras or {})
        super().__init__(message)


@dataclass
class WrittenInputs:
    documents: list[dict] = field(default_factory=list)
    superseded_count: int = 0


#: ``appProperties.kind`` of a copied instrument source file.
SOURCE_FILE_KIND = "instrument-source"


def check_library_sources(drive, sources: list[dict]) -> None:
    """Refuse a start-run whose ``source_files`` name a Drive file outside the
    library's folders (``settings.LIBRARY_SOURCE_FOLDER_IDS``), or one Drive
    cannot find. Called BEFORE any write, so a refusal leaves ``inputs/`` as it
    was. ace-drive can read far more than the person pressing Start; copying
    only from the library's folders keeps it from becoming a way to read any
    file it can see."""
    from django.conf import settings

    if not sources:
        return
    allowed = {f for f in (settings.LIBRARY_SOURCE_FOLDER_IDS or []) if f}
    for src in sources:
        try:
            parents = set(drive.get_parents(src["drive_file_id"]))
        except Exception as exc:  # Drive's 404 or permission error
            raise LibraryRunError(
                409,
                f"The library names {src['name']!r} as the source of "
                f"{src.get('title') or src['block']}, but Drive could not find it. Ask a "
                "library editor to check the instrument's source file.",
                "source_file_missing",
                extras={"block": src["block"], "drive_file_id": src["drive_file_id"]},
            ) from exc
        if not parents & allowed:
            raise LibraryRunError(
                409,
                f"The source file {src['name']!r} is not in the library's Drive folder, so ace-web "
                "will not copy it into this opp.",
                "source_file_not_in_library",
                extras={"block": src["block"], "drive_file_id": src["drive_file_id"]},
            )


def doc_title(title: str, library_version: str, today: dt.date) -> str:
    """``<title> (library <library_version>, <YYYY-MM-DD>)``."""
    return f"{title} (library {library_version}, {today.isoformat()})"


def _find_or_create_folder(drive, parent_id: str, name: str) -> str:
    existing = _find_child_folder(drive.list_files(parent_id), name)
    if existing is not None:
        return existing.id
    return drive.create_folder(parent_id, name)


def write_library_inputs(
    drive,
    *,
    ace_root_folder_id: str,
    opp_slug: str,
    program_id: str,
    library_version: str,
    documents: list[dict],
    today: dt.date,
    source_files: list[dict] | None = None,
) -> WrittenInputs:
    """Write ``documents`` into ``ACE/<opp>/inputs/`` and supersede the last set.

    The earlier library docs are listed BEFORE the new ones are written and
    moved AFTER, so a failure part-way through leaves the previous generation
    in place (a retry then supersedes both it and the partial new set).
    """
    opp_folder = _find_child_folder(drive.list_files(ace_root_folder_id), opp_slug)
    if opp_folder is None:
        raise LibraryRunError(
            404, f"There is no Drive folder for the opp {opp_slug!r}.", "opp_folder_missing",
        )
    inputs_id = _find_or_create_folder(drive, opp_folder.id, INPUTS_FOLDER)
    previous = drive.list_files_with_app_property(inputs_id, "source", LIBRARY_SOURCE)

    written = WrittenInputs()
    for doc in documents:
        name = doc_title(doc["title"], library_version, today)
        props = {
            "source": LIBRARY_SOURCE,
            "kind": doc["kind"],
            "program_id": program_id,
            "library_version": library_version,
        }
        if doc["kind"] == "program-json":
            # ACE parses this one: keep the bytes exactly, never a Doc import.
            name = f"{name}.json"
            file_id = drive.create_text_file(
                inputs_id, name, doc["markdown"], "application/json", app_properties=props,
            )
        else:
            file_id = drive.create_doc_from_markdown(
                inputs_id, name, doc["markdown"], app_properties=props,
            )
        written.documents.append({"kind": doc["kind"], "title": name, "file_id": file_id})

    for src in source_files or []:
        # The published file keeps its own name: ACE matches a [FIXED]
        # instrument to it by name in the inputs manifest.
        props = {
            "source": LIBRARY_SOURCE,
            "kind": SOURCE_FILE_KIND,
            "block": src["block"],
            "program_id": program_id,
            "library_version": library_version,
        }
        file_id = drive.copy_file(
            src["drive_file_id"], inputs_id, src["name"], app_properties=props,
        )
        written.documents.append(
            {"kind": SOURCE_FILE_KIND, "title": src["name"], "file_id": file_id})

    if previous:
        superseded_id = _find_or_create_folder(drive, inputs_id, SUPERSEDED_FOLDER)
        for old in previous:
            drive.move_file(old.id, superseded_id)
        written.superseded_count = len(previous)
    return written


def create_run_session(workspace, opp_slug: str, user, *, program_label: str) -> tuple:
    """The run's Session: user turn ``/ace:run {ws}/{slug}`` + pending assistant
    turn, the same shape ``seed_run_for_opp`` creates. Returns
    ``(session, assistant_message)``."""
    from django.db import transaction
    from django.utils import timezone

    from apps.sessions.models import Message, Session

    command = f"/ace:run {workspace.slug}/{opp_slug}"
    with transaction.atomic():
        session = Session.create_with_owner(
            owner=user,
            title=f"{RUN_SESSION_TITLE_PREFIX} {workspace.slug}/{opp_slug} ({program_label})"[:200],
            backend_kind="cli",
            status="active",
            source="web",
            opp_slug=opp_slug,
            workspace=workspace,
            requested_by=(getattr(user, "email", "") or ""),
        )
        Message.objects.create(
            session=session,
            turn_index=0,
            role="user",
            sender_user=user,
            content={"text": command},
            plaintext=command,
            status="complete",
            completed_at=timezone.now(),
        )
        assistant = Message.objects.create(
            session=session,
            turn_index=1,
            role="assistant",
            content={"text": ""},
            plaintext="",
            status="pending",
        )
    return session, assistant


def idempotency_cache_key(workspace, opp_slug: str, user, key: str) -> str:
    return f"ace:library-run:{workspace.pk}:{opp_slug}:{user.pk}:{key}"


def opp_lock_cache_key(workspace, opp_slug: str) -> str:
    """Held while a start for this opp is in flight, whoever sent it."""
    return f"ace:library-run:opp-lock:{workspace.pk}:{opp_slug}"


def recent_run_session(workspace, opp_slug: str):
    """The newest library-started run session for this opp created within
    ``RECENT_RUN_WINDOW_SECONDS``, or None."""
    from datetime import timedelta

    from django.utils import timezone

    from apps.sessions.models import Session

    since = timezone.now() - timedelta(seconds=RECENT_RUN_WINDOW_SECONDS)
    return (
        Session.objects.filter(
            workspace=workspace,
            opp_slug=opp_slug,
            title__startswith=RUN_SESSION_TITLE_PREFIX,
            created_at__gte=since,
        )
        .order_by("-created_at")
        .first()
    )
