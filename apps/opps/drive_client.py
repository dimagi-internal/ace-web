"""Google Drive client abstraction.

Ported from ../connect-search/backend/app/core/drive.py. The ABC defines the
methods the sync layer uses; GoogleDriveClient is the real implementation
that wraps googleapiclient.discovery.build("drive", "v3", ...). Tests use
FakeDriveClient (apps/opps/tests/fixtures/fake_drive.py) as a drop-in.

The read surface (list_files / get_file / get_content) drives the Workbench.
The write surface (create_folder / upload_file / update_file / copy_file)
supports the web-native opp lifecycle: creating opps, editing artifacts,
and forking runs. Only the four write methods the ace-web app needs are
exposed — unrelated connect-search helpers (create_shortcut, share_file)
are intentionally not ported.
"""
from __future__ import annotations

import base64
import functools
import logging
import random
import threading
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass

from apps.common.db import release_pooled_connections
from apps.service_accounts import registry

log = logging.getLogger(__name__)


class DriveUnreadable(RuntimeError):
    """Drive did not answer, so what is there is UNKNOWN — never "nothing".

    See ``apps/opps/drive_health.py``."""


def q_literal(value: str) -> str:
    """``value`` escaped for use inside a single-quoted Drive ``q`` string.

    Every ``q`` that interpolates a value goes through this: backslash first,
    then the quote, so an id or name can't close the literal and add clauses.
    """
    return str(value).replace("\\", "\\\\").replace("'", "\\'")


# Drive 5xx + 429 are common-enough that letting them surface as Django 500s
# was a real source of perceived flakiness on the opp list and Workbench. Read
# operations are idempotent so retrying is safe; writes are intentionally not
# wrapped because a duplicate create/upload on retry could leak resources.
_RETRYABLE_STATUS = {429, 500, 502, 503, 504}
_RETRY_ATTEMPTS = 3
_RETRY_BASE_DELAY = 0.5  # seconds; effective delays roughly 0.5s, 1.0s, 2.0s + jitter

# A WRITE may only be retried when the failure proves the write was never
# applied. A 429 does: Drive rejects the request at the quota gate, before it
# reaches the operation, so nothing was created and a retry cannot duplicate.
# A 5xx does NOT — the server may have applied the write and failed to answer,
# and a retry would then leak a second copy. That asymmetry is the whole reason
# `_drive_retry` above stays off the write path; it is not a blanket rule about
# writes, it is a rule about what the status tells you.
#
# Without this, one `userRateLimitExceeded` mid-fork aborts a 178-file copy and
# strands a half-populated run (ace-web#758). Rate limits are per-user and
# per-100-seconds, so backing off is the correct and sufficient response.
_RETRYABLE_WRITE_STATUS = {429}
_WRITE_RETRY_ATTEMPTS = 5
_WRITE_RETRY_BASE_DELAY = 2.0  # 2s, 4s, 8s, 16s + jitter — a 100s quota window


def _drive_retry(method):
    """Decorator: retry the wrapped Drive read on transient HttpError 5xx/429.

    Three attempts total with exponential backoff and small jitter. Non-retryable
    statuses (and non-HttpError exceptions) propagate immediately. Each retry is
    logged at WARNING with the underlying status so the cause stays visible
    even though the request ultimately succeeds.
    """

    @functools.wraps(method)
    def _wrapped(self, *args, **kwargs):
        # Local import keeps the module importable in test envs that stub
        # googleapiclient out (e.g. apps/opps/tests/fixtures/fake_drive.py
        # never raises HttpError).
        from googleapiclient.errors import HttpError  # noqa: PLC0415

        last_exc: Exception | None = None
        for attempt in range(1, _RETRY_ATTEMPTS + 1):
            try:
                return method(self, *args, **kwargs)
            except HttpError as exc:
                status = getattr(getattr(exc, "resp", None), "status", None)
                if status not in _RETRYABLE_STATUS or attempt == _RETRY_ATTEMPTS:
                    raise
                delay = _RETRY_BASE_DELAY * (2 ** (attempt - 1))
                delay += random.uniform(0, delay * 0.25)
                log.warning(
                    "drive_retry: %s attempt %d/%d failed status=%s; sleeping %.2fs",
                    method.__name__, attempt, _RETRY_ATTEMPTS, status, delay,
                )
                time.sleep(delay)
                last_exc = exc
        # Defensive — loop above either returns or raises; this is unreachable
        # but mypy / type-checkers like the explicit fallthrough.
        if last_exc is not None:
            raise last_exc
        raise RuntimeError("drive_retry: exhausted attempts without exception")

    return _wrapped


def _drive_write_retry(method):
    """Retry a Drive WRITE, but only on a status that proves it never ran.

    See ``_RETRYABLE_WRITE_STATUS`` for why this is 429-only and not the
    broader ``_RETRYABLE_STATUS`` — a 5xx may mean the write landed and the
    response was lost, and retrying that duplicates.

    Longer and slower than the read retry on purpose: the failure this exists
    for is a per-user, per-100-seconds quota, so the useful move is to wait out
    the window rather than to fail fast.
    """

    @functools.wraps(method)
    def _wrapped(self, *args, **kwargs):
        from googleapiclient.errors import HttpError  # noqa: PLC0415

        for attempt in range(1, _WRITE_RETRY_ATTEMPTS + 1):
            try:
                return method(self, *args, **kwargs)
            except HttpError as exc:
                status = getattr(getattr(exc, "resp", None), "status", None)
                if status not in _RETRYABLE_WRITE_STATUS or attempt == _WRITE_RETRY_ATTEMPTS:
                    raise
                delay = _WRITE_RETRY_BASE_DELAY * (2 ** (attempt - 1))
                delay += random.uniform(0, delay * 0.25)
                log.warning(
                    "drive_write_retry: %s attempt %d/%d rate-limited; sleeping %.2fs",
                    method.__name__, attempt, _WRITE_RETRY_ATTEMPTS, delay,
                )
                time.sleep(delay)
        raise RuntimeError("drive_write_retry: exhausted attempts without exception")

    return _wrapped


@dataclass
class DriveFile:
    id: str
    name: str
    mime_type: str
    web_view_link: str
    path: str = ""  # full slash-separated path from the listing root
    size_bytes: int | None = None
    modified_time: str | None = None                # ISO-8601 string, as returned by Drive
    parent_id: str | None = None                    # immediate parent folder id (optional)
    drive_id: str | None = None                     # shared-drive id; None for My Drive
    # ISO-8601 createdTime; only set by readers that request it
    # (list_files_with_app_property). Unlike modifiedTime, a move never bumps it.
    created_time: str | None = None


@dataclass
class FileContent:
    content: str                                    # UTF-8 for text files; base64 for binary
    content_type: str = "text/plain"               # e.g. "text/markdown", "application/json"
    encoding: str | None = None                     # "base64" for binary files


@dataclass
class ChangesPage:
    """One page of `drive.changes.list` results.

    `changed_file_ids` is the set of file IDs whose state changed (created,
    modified, removed) since the input page token, PLUS the parent folder of
    each one. The parents are what make a NEW file visible: a cached snapshot
    tracks the folders it listed, never a file created after it was cached,
    and Drive does not reliably report the parent folder itself as modified
    when a child is added (docs/architecture/opp-workbench.md § The
    parent-folder blind spot). A screenshot written into a new ``previews/`` folder after
    the run finished was invisible until something else in the run changed. `next_page_token` is the
    token to use on the next `list_changes` call to fetch only what changed
    after this page; it is durable across calls and process restarts.

    `expired` is True when Drive returned 410 Gone on the input token —
    callers should treat all caches scoped to this drive as invalid and
    re-seed via `get_changes_start_page_token`.
    """
    changed_file_ids: set[str]
    next_page_token: str
    expired: bool = False


class DriveClient(ABC):
    """Narrow read-only Drive interface the sync layer depends on."""

    @abstractmethod
    def list_files(
        self, folder_id: str, recursive: bool = False, page_size: int = 100
    ) -> list[DriveFile]:
        """List immediate children of a folder, or the full recursive tree."""

    def list_folder(self, folder_id: str) -> list[DriveFile]:
        """List immediate children of a folder (non-recursive convenience alias)."""
        return self.list_files(folder_id, recursive=False)

    @abstractmethod
    def get_file(self, file_id: str) -> DriveFile:
        """Fetch metadata for a single file or folder."""

    @abstractmethod
    def get_content(
        self, file_id: str, mime_type: str, *, export_as: str | None = None
    ) -> FileContent:
        """Fetch the body of a file. Google Docs types are exported to text/plain
        or text/csv; binary types are returned base64-encoded.

        ``export_as`` overrides the export MIME for a Google-native type on
        THIS read only (e.g. ``text/markdown`` for an ACE-authored prose doc).
        It is deliberately per-call, never a global default: `run_state.yaml`,
        `decisions.yaml` and every verdict are also Google Docs, and exporting
        those as markdown escapes the YAML (``\\---``, ``run\\_id``) and breaks
        the parse. Use `apps.opps.drive_export.prose_export_mime` to decide.
        Ignored for non-Google-native files."""

    def link_shared(self, file_ids: list[str]) -> dict[str, bool]:
        """Which of ``file_ids`` anyone with the link can open.

        MEASURED, never assumed. The public run-summary page tags every
        link it serves with who can open it, and the only honest source
        for a Drive link is the file's own ACL: a file carrying an
        ``anyone`` permission is openable by a partner with no Google
        account, and one that does not is not. Asserting either without
        reading it produces a page that tells a reviewer "Open" next to a
        door that answers "You need access."

        Returns ``{file_id: True|False}`` for every id it could resolve.
        An id ABSENT from the result means **could not tell** — the read
        failed, or this client cannot perform it. Callers must render
        that as unknown; they must NOT default it either way, which is
        the bug this method exists to remove.

        Not abstract: a DriveClient that cannot read ACLs is a valid
        client, it simply knows nothing here, and the base answer ("I
        could resolve none of these") is exactly right for it.
        """
        return {}

    def anyone_roles(self, file_ids: list[str]) -> dict[str, str | None]:
        """``{file_id: role}`` of each file's ``anyone`` (link) permission —
        ``"reader"`` / ``"commenter"`` / ``"writer"``, or None when the file
        has no link permission. An id ABSENT from the result means the ACL
        could not be read (same contract as ``link_shared``). Used by the
        clone to give each copy its original's link sharing: ``files.copy``
        does not carry permissions."""
        return {}

    def set_anyone_role(self, file_id: str, role: str) -> None:
        """Grant anyone-with-the-link ``role`` on ``file_id``."""
        raise NotImplementedError

    def retarget_doc_ids(self, file_id: str, ids: dict[str, str]) -> int:
        """Point a Google Doc's hyperlinks and visible Drive ids at new files:
        every whole source id in ``ids`` (source id -> copy id) is replaced,
        in place, keeping the Doc's formatting. Returns how many occurrences
        were rewritten. Used by the clone (dimagi-internal/ace#2607): a copied
        Doc still links the SOURCE run's files, and a text write-back would
        flatten it. Not abstract: only the clone needs it."""
        raise NotImplementedError(f"{type(self).__name__} cannot retarget Doc ids")

    @abstractmethod
    def create_folder(self, parent_id: str, name: str) -> str:
        """Create a folder under parent_id. Returns new folder ID."""

    @abstractmethod
    def upload_file(
        self, parent_id: str, name: str, content: str, mime_type: str
    ) -> str:
        """Create a new file under parent_id with the given content.
        Returns new file ID."""

    @abstractmethod
    def update_file(self, file_id: str, content: str, mime_type: str) -> None:
        """Replace the content of an existing file."""

    @abstractmethod
    def upload_binary(
        self, parent_id: str, name: str, content: bytes, mime_type: str
    ) -> str:
        """Create a new file under parent_id with binary content (no UTF-8 encode).
        Returns new file ID. Use for audio/video/image/etc."""

    @abstractmethod
    def update_binary(self, file_id: str, content: bytes, mime_type: str) -> None:
        """Replace the content of an existing file with binary bytes."""

    def export_bytes(self, file_id: str, export_mime: str) -> bytes:
        """Export a Google-native file (Doc, Slides, Sheet) as raw bytes in
        ``export_mime`` — e.g. a deck as ``application/pdf``.

        Separate from :meth:`get_content`, which decodes exports to text and
        so cannot carry a PDF. Not abstract: a client that cannot export is
        valid, it just has no in-page viewer for these types.
        """
        raise NotImplementedError(f"{type(self).__name__} cannot export {export_mime}")

    def create_doc_from_markdown(
        self, parent_id: str, name: str, markdown: str,
        app_properties: dict[str, str] | None = None,
    ) -> str:
        """Create a Google Doc under ``parent_id`` from markdown (Drive converts
        ``text/markdown`` on import), tagged with ``app_properties`` so the
        writer can find its own files again. Returns the new file id.

        Not abstract: only writers that need it implement it."""
        raise NotImplementedError(f"{type(self).__name__} cannot create Docs from markdown")

    def create_text_file(
        self, parent_id: str, name: str, content: str, mime_type: str,
        app_properties: dict[str, str] | None = None,
    ) -> str:
        """Create a plain (non-Google) file under ``parent_id``, tagged with
        ``app_properties`` like :meth:`create_doc_from_markdown`. For content a
        machine reads back verbatim (a program.json), which a Doc import would
        reformat. Returns the new file id.

        Not abstract: only writers that need it implement it."""
        raise NotImplementedError(f"{type(self).__name__} cannot create tagged text files")

    def list_files_with_app_property(
        self, folder_id: str, key: str, value: str,
    ) -> list[DriveFile]:
        """Direct (non-recursive) children of ``folder_id`` whose Drive
        ``appProperties[key] == value``. Not abstract, like the above."""
        raise NotImplementedError(f"{type(self).__name__} cannot query appProperties")

    @abstractmethod
    def get_binary(self, file_id: str) -> bytes:
        """Fetch the raw bytes of a Drive file. Unlike ``get_content`` (which
        round-trips through base64 for non-utf8 payloads) this returns raw
        bytes — appropriate for the audio cache + music bed download paths
        where the caller writes the result straight to a local file."""

    @abstractmethod
    def copy_file(
        self, file_id: str, new_parent_id: str, new_name: str | None = None,
        *, app_properties: dict[str, str] | None = None,
    ) -> str:
        """Copy a file to a new parent. Returns new file ID. ``app_properties``
        tags the copy (Drive ``appProperties``)."""

    def get_parents(self, file_id: str) -> list[str]:
        """The ids of the folders a file sits in."""
        raise NotImplementedError

    @abstractmethod
    def move_file(self, file_id: str, new_parent_id: str) -> None:
        """Change file_id's parent to new_parent_id (atomic; no copy).

        Drive supports this via files.update with addParents + removeParents
        query params. Operates on whatever parent(s) the file currently has;
        after the call the file lives only under new_parent_id.
        """

    @abstractmethod
    def trash_folder(self, folder_id: str) -> None:
        """Move a folder (and all descendants) to Drive trash.

        Drive's native trash is 30-day recoverable. We do NOT permanently
        delete — that would defeat accidental-deletion recovery."""

    # --- Changes feed (for cache invalidation) ---

    @abstractmethod
    def get_changes_start_page_token(self) -> str:
        """Return a fresh `pageToken` for `list_changes` from this point in time.

        Used when no token is stored yet, or after a 410 Gone reply forces a
        full re-seed.

        The feed is the service account's whole corpus — every file it can
        see, shared-drive files included — never one shared drive's. Scoping
        to a drive (`driveId=`) requires MEMBERSHIP of that drive, and the SA
        is deliberately shared on the ACE folder only: membership would hand
        it every other folder on the drive. Scoped, every seed 403'd with
        `teamDriveMembershipRequired` (labs, 2026-09-16 → 09-29) and no cache
        entry was ever invalidated by a Drive edit.
        """

    @abstractmethod
    def list_changes(self, page_token: str) -> ChangesPage:
        """Return one page of changes since `page_token`.

        On 410 Gone (token expired), returns a `ChangesPage` with
        `expired=True`, `changed_file_ids=set()`, and `next_page_token=""` —
        callers should re-seed via `get_changes_start_page_token`.

        Drains pagination internally — the caller gets one logical page of
        all changes since `page_token`, with `next_page_token` ready for
        the next call.
        """


def _authorized_http(credentials):
    """The transport for every Google call: it gives the pooled database connection
    back before each request, because an opp page can be many Drive reads
    and goes on after the browser has left."""
    import google_auth_httplib2
    from googleapiclient.http import build_http

    http = google_auth_httplib2.AuthorizedHttp(credentials, http=build_http())
    send = http.request

    @functools.wraps(send)
    def request(*args, **kwargs):
        release_pooled_connections()
        return send(*args, **kwargs)

    http.request = request
    return http


class GoogleDriveClient(DriveClient):
    """Real Google Drive implementation. Requires authenticated credentials."""

    FOLDER_MIME = "application/vnd.google-apps.folder"

    def __init__(self, credentials):
        from googleapiclient.discovery import build
        self._service = build(
            "drive", "v3", http=_authorized_http(credentials), cache_discovery=False)
        self._credentials = credentials
        self._docs_service = None  # Docs v1, built on first retarget_doc_ids
        # Per-thread transports. googleapiclient's service object is shared
        # safely across threads ONLY if each request carries its own http —
        # the underlying httplib2.Http holds a single connection and reusing
        # it concurrently corrupts responses (it surfaces as
        # ConnectionResetError, not as anything that says "threading").
        self._local = threading.local()

    def _thread_http(self):
        """An authorized http bound to the calling thread."""
        http = getattr(self._local, "http", None)
        if http is None:
            http = _authorized_http(self._credentials)
            self._local.http = http
        return http

    # ── Fast paths for bulk run listing ──────────────────────────────────
    # `canopy_agent_runs`'s DriveRunStore negotiates these off the client and
    # falls back to per-run calls when absent. They exist because the
    # fallback costs 1 + 2N sequential round-trips: on a 12-run opp that
    # measured ~25 calls and 30-50s of wall clock, behind a 30s content cache
    # a 50s load can never populate — so every page view paid full price.

    @_drive_retry
    def find_in_folders(self, parent_ids: list[str], name: str) -> dict:
        """{parent_id: DriveFile | None} for `name` under each parent.

        One query per chunk of parents instead of one listing per parent.
        Chunked because the `q` string is bounded and a long OR-list is
        rejected whole — a 400 here would look like "the opp has no runs".
        """
        out: dict[str, DriveFile | None] = {pid: None for pid in parent_ids}
        if not parent_ids:
            return out
        escaped = q_literal(name)
        CHUNK = 25
        for i in range(0, len(parent_ids), CHUNK):
            chunk = parent_ids[i:i + CHUNK]
            parents = " or ".join(f"'{q_literal(pid)}' in parents" for pid in chunk)
            page_token = None
            while True:
                resp = self._service.files().list(
                    q=f"({parents}) and name = '{escaped}' and trashed = false",
                    fields=(
                        "nextPageToken, "
                        "files(id, name, mimeType, webViewLink, size, "
                        "modifiedTime, driveId, parents)"
                    ),
                    pageSize=100,
                    pageToken=page_token,
                    supportsAllDrives=True,
                    includeItemsFromAllDrives=True,
                ).execute()
                for f in resp.get("files", []):
                    for parent in f.get("parents", []) or []:
                        if parent in out:
                            out[parent] = DriveFile(
                                id=f["id"],
                                name=f["name"],
                                mime_type=f["mimeType"],
                                web_view_link=f.get("webViewLink", ""),
                                path=f["name"],
                                size_bytes=int(f["size"]) if f.get("size") else None,
                                modified_time=f.get("modifiedTime"),
                                parent_id=parent,
                                drive_id=f.get("driveId"),
                            )
                page_token = resp.get("nextPageToken")
                if not page_token:
                    break
        return out

    def link_shared(self, file_ids: list[str]) -> dict[str, bool]:
        """Concurrent ``permissions.list`` per file — see the base docstring.

        ``files.get(fields="permissions")`` is NOT a substitute and was
        tried first: on the ACE shared drive it returns an EMPTY list for
        every file, including ones that are demonstrably anyone-with-link
        readable, so a reader built on it would have called every
        deliverable admin-only. ``permissions.list`` returns the real ACL
        — verified 2026-08-26 against the spark-facilitator run: the
        training LLO guide (anonymously reachable, 307) carries
        ``{'id': 'anyoneWithLink', 'type': 'anyone', 'role': 'commenter'}``
        and the PDD (anonymously 401) carries no ``anyone`` entry at all.

        Any ``anyone`` permission counts regardless of role — reader,
        commenter and writer all mean the link opens without an account.

        One failure costs that id, not the batch: it is omitted from the
        result, which the caller renders as unknown.
        """
        from concurrent.futures import ThreadPoolExecutor

        out: dict[str, bool] = {}
        ids = [fid for fid in dict.fromkeys(file_ids) if fid]
        if not ids:
            return out

        def _one(file_id: str):
            try:
                resp = self._service.permissions().list(
                    fileId=file_id,
                    fields="permissions(id,type,role)",
                    supportsAllDrives=True,
                ).execute(http=self._thread_http())
            except Exception:  # noqa: BLE001
                log.warning("link_shared failed for %s", file_id, exc_info=True)
                return file_id, None
            perms = resp.get("permissions") or []
            return file_id, any(p.get("type") == "anyone" for p in perms)

        with ThreadPoolExecutor(max_workers=8) as pool:
            for file_id, shared in pool.map(_one, ids):
                if shared is not None:
                    out[file_id] = shared
        return out

    def get_contents(self, specs: list) -> dict:
        """{file_id: text} for many files, concurrently.

        One failed read must not sink the batch — a single unreadable
        run_state should cost that row, not the whole page — so failures are
        logged and omitted rather than raised.
        """
        from concurrent.futures import ThreadPoolExecutor

        out: dict[str, str] = {}
        if not specs:
            return out

        def _one(spec):
            file_id, mime_type = spec
            try:
                return file_id, self._get_content_threadsafe(file_id, mime_type)
            except Exception:  # noqa: BLE001
                log.warning("bulk read failed for %s", file_id, exc_info=True)
                return file_id, None

        # Bounded: Drive rate-limits per user, and the win is already ~10x by
        # 8 workers. More would trade throughput for 403 rateLimitExceeded.
        with ThreadPoolExecutor(max_workers=8) as pool:
            for file_id, text in pool.map(_one, specs):
                if text is not None:
                    out[file_id] = text
        return out

    def get_binary_threadsafe(self, file_id: str) -> bytes:
        """``get_binary`` with a per-thread transport, so callers may fan out
        across a thread pool (the simulation store's Drive sync)."""
        content = self._service.files().get_media(fileId=file_id).execute(
            http=self._thread_http())
        return content if isinstance(content, bytes) else content.encode("utf-8")

    @_drive_retry
    def _get_content_threadsafe(self, file_id: str, mime_type: str) -> str:
        """get_content's read path, but with a per-thread transport."""
        http = self._thread_http()
        if mime_type.startswith("application/vnd.google-apps."):
            export_mime = "text/csv" if mime_type.endswith(".spreadsheet") else "text/plain"
            content = self._service.files().export(
                fileId=file_id, mimeType=export_mime
            ).execute(http=http)
        else:
            content = self._service.files().get_media(fileId=file_id).execute(http=http)
        if isinstance(content, bytes):
            try:
                return content.decode("utf-8")
            except UnicodeDecodeError:
                import base64
                return base64.b64encode(content).decode("ascii")
        return content

    @_drive_retry
    def list_files(
        self, folder_id: str, recursive: bool = False, page_size: int = 100
    ) -> list[DriveFile]:
        results: list[DriveFile] = []
        self._list_folder(folder_id, path="", results=results, recursive=recursive,
                          page_size=page_size)
        return results

    def _list_folder(
        self, folder_id: str, path: str, results: list, recursive: bool, page_size: int
    ):
        page_token = None
        while True:
            response = self._service.files().list(
                q=f"'{q_literal(folder_id)}' in parents and trashed = false",
                fields=(
                    "nextPageToken, "
                    "files(id, name, mimeType, webViewLink, size, modifiedTime, driveId)"
                ),
                pageSize=page_size,
                pageToken=page_token,
                supportsAllDrives=True,
                includeItemsFromAllDrives=True,
            ).execute(http=self._thread_http())

            for f in response.get("files", []):
                file_path = f"{path}/{f['name']}" if path else f["name"]
                if f["mimeType"] == self.FOLDER_MIME:
                    if recursive:
                        self._list_folder(f["id"], file_path, results, True, page_size)
                    else:
                        results.append(self._to_drive_file(f, file_path))
                else:
                    results.append(self._to_drive_file(f, file_path))

            page_token = response.get("nextPageToken")
            if not page_token:
                break

    @staticmethod
    def _to_drive_file(f: dict, path: str) -> DriveFile:
        size = f.get("size")
        return DriveFile(
            id=f["id"],
            name=f["name"],
            mime_type=f["mimeType"],
            web_view_link=f.get("webViewLink", ""),
            path=path,
            size_bytes=int(size) if size is not None else None,
            modified_time=f.get("modifiedTime"),
            drive_id=f.get("driveId") or None,
        )

    @_drive_retry
    def get_file(self, file_id: str) -> DriveFile:
        f = self._service.files().get(
            fileId=file_id,
            fields="id, name, mimeType, webViewLink, size, modifiedTime, driveId",
            supportsAllDrives=True,
        ).execute()
        return self._to_drive_file(f, path=f["name"])

    @_drive_retry
    def get_content(
        self, file_id: str, mime_type: str, *, export_as: str | None = None
    ) -> FileContent:
        export_map = {
            "application/vnd.google-apps.document": ("text/plain", "text/plain"),
            "application/vnd.google-apps.spreadsheet": ("text/csv", "text/csv"),
            "application/vnd.google-apps.presentation": ("text/plain", "text/plain"),
        }
        if mime_type in export_map:
            export_mime, content_type = export_map[mime_type]
            if export_as:
                export_mime = content_type = export_as
            content = self._service.files().export(
                fileId=file_id, mimeType=export_mime
            ).execute()
            text = content.decode("utf-8") if isinstance(content, bytes) else content
            return FileContent(content=text, content_type=content_type)

        # Regular file download.
        content = self._service.files().get_media(fileId=file_id).execute()
        if isinstance(content, bytes):
            try:
                text = content.decode("utf-8")
                return FileContent(content=text, content_type=mime_type)
            except UnicodeDecodeError:
                return FileContent(
                    content=base64.b64encode(content).decode("ascii"),
                    content_type=mime_type,
                    encoding="base64",
                )
        return FileContent(content=content, content_type=mime_type)

    def anyone_roles(self, file_ids: list[str]) -> dict[str, str | None]:
        """Concurrent ``permissions.list`` (see ``link_shared`` for why not
        ``files.get``). A failed read omits the id: unknown, not unshared."""
        from concurrent.futures import ThreadPoolExecutor

        ids = [fid for fid in dict.fromkeys(file_ids) if fid]

        def _one(file_id: str):
            try:
                resp = self._service.permissions().list(
                    fileId=file_id, fields="permissions(type,role)", supportsAllDrives=True,
                ).execute(http=self._thread_http())
            except Exception:  # noqa: BLE001
                log.warning("anyone_roles failed for %s", file_id, exc_info=True)
                return file_id, False, None
            role = next(
                (p.get("role") for p in resp.get("permissions") or [] if p.get("type") == "anyone"),
                None,
            )
            return file_id, True, role

        out: dict[str, str | None] = {}
        with ThreadPoolExecutor(max_workers=8) as pool:
            for file_id, ok, role in pool.map(_one, ids):
                if ok:
                    out[file_id] = role
        return out

    @_drive_write_retry
    def set_anyone_role(self, file_id: str, role: str) -> None:
        self._service.permissions().create(
            fileId=file_id, body={"type": "anyone", "role": role},
            supportsAllDrives=True, fields="id",
        ).execute()

    def _docs(self):
        """The Docs v1 service, built once. The SA's ``drive`` scope is one
        the Docs API accepts, so no extra scope is needed."""
        docs = self._docs_service
        if docs is None:
            from googleapiclient.discovery import build
            docs = build(
                "docs", "v1", http=_authorized_http(self._credentials), cache_discovery=False)
            self._docs_service = docs
        return docs

    # Retried as a whole on 429 only (the write never ran): each attempt
    # re-reads the Doc, so a retry computes its requests from current state.
    @_drive_write_retry
    def retarget_doc_ids(self, file_id: str, ids: dict[str, str]) -> int:
        from apps.opps.doc_ids import retarget_requests

        docs = self._docs()
        doc = docs.documents().get(documentId=file_id).execute()
        requests, occurrences = retarget_requests(doc, ids)
        if requests:
            docs.documents().batchUpdate(
                documentId=file_id, body={"requests": requests}
            ).execute()
        return occurrences

    def create_folder(self, parent_id: str, name: str) -> str:
        body = {
            "name": name,
            "mimeType": self.FOLDER_MIME,
            "parents": [parent_id],
        }
        resp = self._service.files().create(
            body=body, fields="id", supportsAllDrives=True
        ).execute()
        return resp["id"]

    def upload_file(
        self, parent_id: str, name: str, content: str, mime_type: str
    ) -> str:
        from googleapiclient.http import MediaInMemoryUpload
        body = {"name": name, "parents": [parent_id]}
        media = MediaInMemoryUpload(content.encode("utf-8"), mimetype=mime_type)
        resp = self._service.files().create(
            body=body, media_body=media, fields="id", supportsAllDrives=True
        ).execute()
        return resp["id"]

    @_drive_write_retry
    def create_doc_from_markdown(
        self, parent_id: str, name: str, markdown: str,
        app_properties: dict[str, str] | None = None,
    ) -> str:
        from googleapiclient.http import MediaInMemoryUpload
        body: dict = {
            "name": name,
            "parents": [parent_id],
            # Asking for a Google Doc with a text/markdown upload makes Drive
            # convert the markdown (headings, lists, tables, links) on import.
            "mimeType": "application/vnd.google-apps.document",
        }
        if app_properties:
            body["appProperties"] = dict(app_properties)
        media = MediaInMemoryUpload(markdown.encode("utf-8"), mimetype="text/markdown")
        resp = self._service.files().create(
            body=body, media_body=media, fields="id", supportsAllDrives=True
        ).execute()
        return resp["id"]

    @_drive_write_retry
    def create_text_file(
        self, parent_id: str, name: str, content: str, mime_type: str,
        app_properties: dict[str, str] | None = None,
    ) -> str:
        from googleapiclient.http import MediaInMemoryUpload
        body: dict = {"name": name, "parents": [parent_id], "mimeType": mime_type}
        if app_properties:
            body["appProperties"] = dict(app_properties)
        media = MediaInMemoryUpload(content.encode("utf-8"), mimetype=mime_type)
        resp = self._service.files().create(
            body=body, media_body=media, fields="id", supportsAllDrives=True
        ).execute()
        return resp["id"]

    @_drive_retry
    def list_files_with_app_property(
        self, folder_id: str, key: str, value: str,
    ) -> list[DriveFile]:
        results: list[DriveFile] = []
        page_token = None
        while True:
            response = self._service.files().list(
                q=(
                    f"'{q_literal(folder_id)}' in parents and trashed = false and "
                    f"appProperties has {{ key='{q_literal(key)}' and value='{q_literal(value)}' }}"
                ),
                fields=(
                    "nextPageToken, "
                    "files(id, name, mimeType, webViewLink, size, modifiedTime, createdTime, "
                    "driveId)"
                ),
                pageSize=100,
                pageToken=page_token,
                supportsAllDrives=True,
                includeItemsFromAllDrives=True,
            ).execute(http=self._thread_http())
            for f in response.get("files", []):
                df = self._to_drive_file(f, f["name"])
                df.created_time = f.get("createdTime")
                results.append(df)
            page_token = response.get("nextPageToken")
            if not page_token:
                return results

    def update_file(self, file_id: str, content: str, mime_type: str) -> None:
        from googleapiclient.http import MediaInMemoryUpload
        media = MediaInMemoryUpload(content.encode("utf-8"), mimetype=mime_type)
        self._service.files().update(
            fileId=file_id, media_body=media, supportsAllDrives=True
        ).execute()

    def upload_binary(
        self, parent_id: str, name: str, content: bytes, mime_type: str
    ) -> str:
        from googleapiclient.http import MediaInMemoryUpload
        body = {"name": name, "parents": [parent_id]}
        media = MediaInMemoryUpload(content, mimetype=mime_type)
        resp = self._service.files().create(
            body=body, media_body=media, fields="id", supportsAllDrives=True
        ).execute()
        return resp["id"]

    def update_binary(self, file_id: str, content: bytes, mime_type: str) -> None:
        from googleapiclient.http import MediaInMemoryUpload
        media = MediaInMemoryUpload(content, mimetype=mime_type)
        self._service.files().update(
            fileId=file_id, media_body=media, supportsAllDrives=True
        ).execute()

    @_drive_retry
    def export_bytes(self, file_id: str, export_mime: str) -> bytes:
        content = self._service.files().export(fileId=file_id, mimeType=export_mime).execute()
        return content if isinstance(content, bytes) else str(content).encode("utf-8")

    @_drive_retry
    def get_binary(self, file_id: str) -> bytes:
        content = self._service.files().get_media(fileId=file_id).execute()
        if isinstance(content, bytes):
            return content
        # googleapiclient sometimes returns str for tiny payloads; coerce.
        if isinstance(content, str):
            return content.encode("latin-1")
        raise TypeError(
            f"Unexpected Drive get_media return type: {type(content).__name__}"
        )

    @_drive_write_retry
    def copy_file(
        self, file_id: str, new_parent_id: str, new_name: str | None = None,
        *, app_properties: dict[str, str] | None = None,
    ) -> str:
        body: dict = {"parents": [new_parent_id]}
        if new_name:
            body["name"] = new_name
        if app_properties:
            body["appProperties"] = dict(app_properties)
        # Per-thread http: the clone copies on a worker pool (ace-web#864).
        resp = self._service.files().copy(
            fileId=file_id, body=body, fields="id", supportsAllDrives=True
        ).execute(http=self._thread_http())
        return resp["id"]

    @_drive_retry
    def get_parents(self, file_id: str) -> list[str]:
        meta = self._service.files().get(
            fileId=file_id, fields="parents", supportsAllDrives=True,
        ).execute()
        return list(meta.get("parents", []))

    @_drive_retry
    def move_file(self, file_id: str, new_parent_id: str) -> None:
        # First fetch the file's current parents so removeParents is exact.
        meta = self._service.files().get(
            fileId=file_id, fields="parents", supportsAllDrives=True,
        ).execute()
        old_parents = ",".join(meta.get("parents", []))
        self._service.files().update(
            fileId=file_id,
            addParents=new_parent_id,
            removeParents=old_parents,
            fields="id, parents",
            supportsAllDrives=True,
        ).execute()

    def trash_folder(self, folder_id: str) -> None:
        self._service.files().update(
            fileId=folder_id,
            body={"trashed": True},
            supportsAllDrives=True,
        ).execute()

    @_drive_retry
    def get_changes_start_page_token(self) -> str:
        resp = self._service.changes().getStartPageToken(supportsAllDrives=True).execute()
        return resp["startPageToken"]

    @_drive_retry
    def list_changes(self, page_token: str) -> ChangesPage:
        from googleapiclient.errors import HttpError  # noqa: PLC0415

        changed: set[str] = set()
        token = page_token
        try:
            while True:
                kwargs: dict = {
                    "pageToken": token,
                    "fields": (
                        "newStartPageToken,nextPageToken,"
                        "changes(fileId,removed,file(parents))"
                    ),
                    "supportsAllDrives": True,
                    "includeItemsFromAllDrives": True,
                    "pageSize": 1000,
                    "spaces": "drive",
                }
                resp = self._service.changes().list(**kwargs).execute()
                for c in resp.get("changes", []):
                    fid = c.get("fileId")
                    if fid:
                        changed.add(fid)
                    # A removed file carries no `file`; its parent is unknown.
                    changed.update((c.get("file") or {}).get("parents") or [])
                next_token = resp.get("nextPageToken")
                if next_token:
                    token = next_token
                    continue
                # End of pagination: capture newStartPageToken for next observe.
                return ChangesPage(
                    changed_file_ids=changed,
                    next_page_token=resp.get("newStartPageToken", token),
                    expired=False,
                )
        except HttpError as exc:
            status = getattr(getattr(exc, "resp", None), "status", None)
            if status in (410, "410"):
                return ChangesPage(
                    changed_file_ids=set(), next_page_token="", expired=True,
                )
            raise


class DriveServiceAccountNotConfigured(RuntimeError):
    """Kept as a backward-compatible alias. New code should catch
    ServiceAccountNotFound from the registry instead."""


def get_drive_client(
    workspace=None, on_behalf_of: str | None = None,
) -> GoogleDriveClient:
    """Return a Drive client backed by the 'ace-drive' service account.

    Args:
        workspace: Optional Workspace; when provided, the AccessLog row
            is annotated with `workspace_slug`. The credential itself is
            shared across all workspaces (one `ace-drive` SA), so this
            is purely for audit attribution.
        on_behalf_of: Optional email to impersonate via domain-wide delegation.
            Requires a matching ImpersonationGrant in the registry.
    """
    context: dict = {"caller": "opps.drive_client"}
    if workspace is not None:
        context["workspace_slug"] = workspace.slug
    creds = registry.get_credentials(
        "ace-drive",
        on_behalf_of=on_behalf_of,
        context=context,
    )
    return GoogleDriveClient(creds)
