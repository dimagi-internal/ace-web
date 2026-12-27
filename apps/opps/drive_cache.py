"""TTL cache wrapper for DriveClient.

The Workbench's per-page Drive workload is dominated by ``list_files``
(every folder + recursive subfolder walk) and ``get_content`` (state.yaml,
opp.yaml, every verdict YAML). On a real opp this lands at ~25-40 Drive
calls × 150-300 ms each = 5-25 s wall clock per page load.

This module wraps any ``DriveClient`` with a Django-cache-backed layer
that serves repeated calls from the cache for a short TTL (default 30 s).
Within the TTL, consecutive page loads land in single-digit ms; outside
the TTL, calls fall through to Drive and refill the cache.

Cache keys are versioned so a manifest / schema bump is a one-line change
without a Redis flush.

Force-refresh: pass ``bypass=True`` when constructing the wrapper. Reads
skip the cache but writes still populate it, so a "Refresh" button can
yield fresh data without leaving stale entries behind.

Mutating methods (``upload_file``, ``update_file``, ``create_folder``,
``copy_file``, ``trash_folder``) pass through to the wrapped client and
invalidate the relevant ``list_files`` / ``get_content`` keys so the next
read sees the post-write state.

Future work — fingerprint validation: replace the TTL with a cheap
"has anything moved?" check (e.g. ``files.list`` over the opp's anchor
folders comparing modifiedTime against a stored fingerprint). Until
that lands, the TTL strikes the operator-friendly balance: edits in
Drive show up within ~30 s, and pages within that window are instant.
"""
from __future__ import annotations

import logging
from collections.abc import Callable, Iterable
from typing import Any

from django.conf import settings
from django.core.cache import cache

from apps.opps.drive_client import (
    ChangesPage,
    DriveClient,
    DriveFile,
    DriveUnreadable,
    FileContent,
)
from apps.opps.touched_tracker import current_tracker

log = logging.getLogger(__name__)

_KEY_VERSION = "v1"
_DEFAULT_TTL = 30
_GOOGLE_DOC = "application/vnd.google-apps.document"


def _cache_ttl() -> int:
    return int(getattr(settings, "OPPS_DRIVE_CACHE_SECONDS", _DEFAULT_TTL))


def _list_key(folder_id: str, recursive: bool) -> str:
    return f"drive:{_KEY_VERSION}:list:{folder_id}:{int(bool(recursive))}"


def _find_key(parent_ids: list[str], name: str) -> str:
    """Stable across parent ORDER — the caller builds the list from a folder
    listing whose order Drive does not guarantee, and an order-sensitive key
    would miss on every other request."""
    import hashlib

    digest = hashlib.sha1(
        ("|".join(sorted(parent_ids)) + "::" + name).encode()
    ).hexdigest()[:16]
    return f"drive:{_KEY_VERSION}:find:{digest}"


def _content_key(file_id: str, mime_type: str, export_as: str | None = None) -> str:
    # ``export_as`` is part of the key: the same file exported as text/plain
    # and as text/markdown are different bodies, and collapsing them would
    # serve a prose reader the plain-text export (or worse, hand a YAML
    # reader a markdown-escaped body).
    suffix = f":as={export_as}" if export_as else ""
    return f"drive:{_KEY_VERSION}:body:{file_id}:{mime_type}{suffix}"


def _file_meta_key(file_id: str) -> str:
    return f"drive:{_KEY_VERSION}:meta:{file_id}"


def _link_shared_key(file_id: str) -> str:
    return f"drive:{_KEY_VERSION}:linkshare:{file_id}"


def _invalidate_folder_listings(folder_id: str) -> None:
    cache.delete_many([_list_key(folder_id, False), _list_key(folder_id, True)])


def _invalidate_file(file_id: str, mime_types: Iterable[str] = ()) -> None:
    keys = [_file_meta_key(file_id)]
    keys.extend(_content_key(file_id, mt) for mt in mime_types)
    cache.delete_many(keys)


class CachedDriveClient(DriveClient):
    """Decorator over an underlying DriveClient with TTL caching.

    Reads (``list_files``, ``list_folder``, ``get_content``, ``get_file``)
    consult the cache first and refill on miss. Writes pass through and
    invalidate. The wrapped client is opaque — any DriveClient impl
    (Google, fake, in-memory) works.
    """

    def __init__(
        self,
        inner: DriveClient,
        *,
        ttl_seconds: int | None = None,
        bypass: bool = False,
    ) -> None:
        self._inner = inner
        self._ttl = ttl_seconds if ttl_seconds is not None else _cache_ttl()
        self._bypass = bypass
        #: Every read that failed through this client, whoever caught it. A
        #: non-empty list means the answer built from it has holes in it: say
        #: so, and do not cache it (apps/opps/drive_health.py).
        self.read_failures: list[DriveUnreadable] = []

    def _read(self, what: str, fn: Callable[[], Any]) -> Any:
        """Run one Drive read; a failure is recorded, then raised as
        ``DriveUnreadable`` so no caller has to know the transport's errors."""
        try:
            return fn()
        except DriveUnreadable as exc:
            self.read_failures.append(exc)
            raise
        except Exception as exc:
            failure = DriveUnreadable(f"{what}: {type(exc).__name__}")
            self.read_failures.append(failure)
            raise failure from exc

    # --- Reads ---

    def list_files(
        self, folder_id: str, recursive: bool = False, page_size: int = 100
    ) -> list[DriveFile]:
        key = _list_key(folder_id, recursive)
        if not self._bypass:
            hit = cache.get(key)
            if hit is not None:
                tracker = current_tracker()
                if tracker is not None:
                    # Record the parent folder itself, not just children.
                    # Drive bumps a folder's modifiedTime when its children
                    # change (added / removed / renamed), so the parent ID
                    # showing up in the changes feed is what tells us a new
                    # run folder appeared under runs/. Without this, adding
                    # a new run never invalidates the OppCard cache because
                    # the new run folder's own ID was never tracked.
                    tracker.record(folder_id)
                    for f in hit:
                        tracker.record(f.id, f.modified_time)
                return hit
        result = self._read(f"list {folder_id}", lambda: self._inner.list_files(
            folder_id, recursive=recursive, page_size=page_size))
        cache.set(key, result, timeout=self._ttl)
        tracker = current_tracker()
        if tracker is not None:
            tracker.record(folder_id)
            for f in result:
                tracker.record(f.id, f.modified_time)
        return result

    def list_folder(self, folder_id: str) -> list[DriveFile]:
        return self.list_files(folder_id, recursive=False)

    def get_file(self, file_id: str) -> DriveFile:
        key = _file_meta_key(file_id)
        if not self._bypass:
            hit = cache.get(key)
            if hit is not None:
                tracker = current_tracker()
                if tracker is not None:
                    tracker.record(hit.id, hit.modified_time)
                return hit
        result = self._read(f"file {file_id}", lambda: self._inner.get_file(file_id))
        cache.set(key, result, timeout=self._ttl)
        tracker = current_tracker()
        if tracker is not None:
            tracker.record(result.id, result.modified_time)
        return result

    def get_content(
        self, file_id: str, mime_type: str, *, export_as: str | None = None
    ) -> FileContent:
        key = _content_key(file_id, mime_type, export_as)
        if not self._bypass:
            hit = cache.get(key)
            if hit is not None:
                tracker = current_tracker()
                if tracker is not None:
                    tracker.record(file_id)
                return hit
        result = self._read(f"content {file_id}", lambda: self._inner.get_content(
            file_id, mime_type, export_as=export_as))
        cache.set(key, result, timeout=self._ttl)
        tracker = current_tracker()
        if tracker is not None:
            tracker.record(file_id)
        return result

    # --- Bulk fast paths (see GoogleDriveClient) ---------------------------
    # Exposed here as well as on the inner client because DriveRunStore
    # negotiates them with getattr(): if the WRAPPER lacks them, every request
    # silently takes the slow per-run path and the optimisation is inert.

    def find_in_folders(self, parent_ids: list[str], name: str) -> dict:
        """{parent_id: DriveFile | None}.

        When the inner client cannot batch, this SYNTHESISES the same answer
        from per-folder listings rather than returning {}. An empty dict here
        is a legitimate answer — "no folder holds that file" — so a wrapper
        that returned {} to mean "I can't do this" would be silently
        indistinguishable from "there are no runs", and callers would render
        an opp as empty. Slower, never wrong.
        """
        finder = getattr(self._inner, "find_in_folders", None)
        if not callable(finder):
            out: dict = {}
            for pid in parent_ids:
                match = next(
                    (f for f in self.list_files(pid) if f.name == name), None
                )
                out[pid] = match
            return out
        key = _find_key(parent_ids, name)
        if not self._bypass:
            hit = cache.get(key)
            if hit is not None:
                return hit
        result = self._read(f"find {name}", lambda: finder(parent_ids, name))
        cache.set(key, result, timeout=self._ttl)
        return result

    def link_shared(self, file_ids: list[str]) -> dict[str, bool]:
        """Per-id cached ACL reads; only the misses reach Drive.

        A file's sharing state changes about as often as its content, so
        it rides the same TTL. Only resolved answers are cached — an id
        the inner client could NOT resolve is left out, so a transient
        Drive failure does not pin "unknown" onto a link for the rest of
        the TTL.
        """
        out: dict[str, bool] = {}
        misses: list[str] = []
        for file_id in dict.fromkeys(file_ids):
            if not file_id:
                continue
            if not self._bypass:
                hit = cache.get(_link_shared_key(file_id))
                if hit is not None:
                    out[file_id] = bool(hit)
                    continue
            misses.append(file_id)

        if misses:
            fetched = self._inner.link_shared(misses)
            for file_id, shared in fetched.items():
                out[file_id] = bool(shared)
                cache.set(_link_shared_key(file_id), bool(shared), timeout=self._ttl)
        return out

    def get_contents(self, specs: list) -> dict:
        """Serve what the cache already holds; fetch only the misses in bulk.

        Keyed identically to ``get_content``, so a bulk read warms the cache
        for later single reads and vice versa. This is where the repeat-visit
        win comes from: historical runs never change, so after one load only
        the active run's state is actually re-fetched.
        """
        out: dict[str, str] = {}
        misses: list = []
        for file_id, mime_type in specs:
            if not self._bypass:
                hit = cache.get(_content_key(file_id, mime_type))
                if hit is not None:
                    out[file_id] = hit.content
                    tracker = current_tracker()
                    if tracker is not None:
                        tracker.record(file_id)
                    continue
            misses.append((file_id, mime_type))

        bulk = getattr(self._inner, "get_contents", None)
        if misses and callable(bulk):
            fetched = self._read("bulk content", lambda: bulk(misses))
            # The inner client omits a body it could not read rather than
            # raising. The omission is the only trace, so record it here.
            self.read_failures.extend(
                DriveUnreadable(f"content {fid}: omitted from a bulk read")
                for fid, _ in misses if fid not in fetched
            )
        else:
            fetched = {}
            for fid, mt in misses:
                try:
                    fetched[fid] = self._read(
                        f"content {fid}",
                        lambda fid=fid, mt=mt: self._inner.get_content(fid, mt).content,
                    )
                except DriveUnreadable:
                    continue  # recorded; same omission as the bulk path

        mime_by_id = dict(specs)
        for file_id, text in fetched.items():
            out[file_id] = text
            cache.set(
                _content_key(file_id, mime_by_id.get(file_id, "")),
                FileContent(content=text, content_type=mime_by_id.get(file_id, "text/plain")),
                timeout=self._ttl,
            )
            tracker = current_tracker()
            if tracker is not None:
                tracker.record(file_id)
        return out

    # --- Writes (pass-through + invalidate) ---

    def create_folder(self, parent_id: str, name: str) -> str:
        result = self._inner.create_folder(parent_id, name)
        _invalidate_folder_listings(parent_id)
        return result

    def upload_file(
        self, parent_id: str, name: str, content: str, mime_type: str
    ) -> str:
        result = self._inner.upload_file(parent_id, name, content, mime_type)
        _invalidate_folder_listings(parent_id)
        return result

    def anyone_roles(self, file_ids: list[str]) -> dict[str, str | None]:
        # Uncached: only the clone reads it, once per file.
        return self._inner.anyone_roles(file_ids)

    def set_anyone_role(self, file_id: str, role: str) -> None:
        self._inner.set_anyone_role(file_id, role)
        # The cached link_shared answer for this file is now stale.
        cache.delete(_link_shared_key(file_id))

    def update_file(self, file_id: str, content: str, mime_type: str) -> None:
        self._inner.update_file(file_id, content, mime_type)
        _invalidate_file(file_id, mime_types=(mime_type,))

    def retarget_doc_ids(self, file_id: str, ids: dict[str, str]) -> int:
        n = self._inner.retarget_doc_ids(file_id, ids)
        if n:
            # The Doc's body changed: drop its metadata, its native read, and
            # the prose exports readers key separately (see _content_key).
            _invalidate_file(file_id, mime_types=(_GOOGLE_DOC,))
            cache.delete_many([
                _content_key(file_id, _GOOGLE_DOC, export_as)
                for export_as in ("text/plain", "text/markdown", "text/html")
            ])
        return n

    def upload_binary(
        self, parent_id: str, name: str, content: bytes, mime_type: str
    ) -> str:
        result = self._inner.upload_binary(parent_id, name, content, mime_type)
        _invalidate_folder_listings(parent_id)
        return result

    def update_binary(self, file_id: str, content: bytes, mime_type: str) -> None:
        self._inner.update_binary(file_id, content, mime_type)
        _invalidate_file(file_id, mime_types=(mime_type,))

    def get_binary(self, file_id: str) -> bytes:
        # Binary content is large and per-file unique; no caching layer.
        return self._inner.get_binary(file_id)

    def export_bytes(self, file_id: str, export_mime: str) -> bytes:
        # Same reasoning as get_binary: large, per-file, not worth caching.
        return self._inner.export_bytes(file_id, export_mime)

    def list_files_with_app_property(
        self, folder_id: str, key: str, value: str,
    ) -> list[DriveFile]:
        # Uncached: its one reader (library_build) caches its own answer and
        # drops it when a library run writes new inputs.
        return self._inner.list_files_with_app_property(folder_id, key, value)

    def copy_file(
        self, file_id: str, new_parent_id: str, new_name: str | None = None,
        *, app_properties: dict[str, str] | None = None,
    ) -> str:
        if app_properties:
            result = self._inner.copy_file(
                file_id, new_parent_id, new_name, app_properties=app_properties)
        else:
            result = self._inner.copy_file(file_id, new_parent_id, new_name)
        _invalidate_folder_listings(new_parent_id)
        return result

    def get_parents(self, file_id: str) -> list[str]:
        return self._inner.get_parents(file_id)

    def move_file(self, file_id: str, new_parent_id: str) -> None:
        self._inner.move_file(file_id, new_parent_id)
        # The file's old parent listing is now stale, but we don't know it
        # without an extra Drive lookup. Best-effort: invalidate new parent
        # and the file_id itself; the old parent's TTL will expire shortly.
        _invalidate_folder_listings(new_parent_id)
        _invalidate_file(file_id)

    def trash_folder(self, folder_id: str) -> None:
        self._inner.trash_folder(folder_id)
        # Best-effort: invalidate the trashed folder + any recursive listing
        # we may have served that included it. Without listing the parent
        # we can't reach the parent's listing key here, but the parent's
        # TTL will expire shortly. Trashing is rare enough that this is fine.
        _invalidate_folder_listings(folder_id)

    # --- Changes feed (pass-through; caching layer doesn't buffer these) ---

    def get_changes_start_page_token(self) -> str:
        return self._inner.get_changes_start_page_token()

    def list_changes(self, page_token: str) -> ChangesPage:
        return self._inner.list_changes(page_token)
