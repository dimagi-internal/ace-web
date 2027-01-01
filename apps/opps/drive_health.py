"""Telling "Drive did not answer" from "there is nothing there".

Drive is the source of truth for every opp, so a failed read used to reach
people as an absence: an empty opps list, a 404, a run page whose every row
said "Not created" (ace-web#938). The rule, on every surface that reads Drive:

- the answer itself could not be read -> raise ``DriveUnreadable`` (a 503 with
  words a partner can act on, mapped once in ``apps/api/api.py``);
- part of it could not be read -> serve the rest, SAY which part, and never
  store it in a cache;
- both are logged at ERROR, which production reports to canopy
  (``apps/analytics/error_reports.py``).

``CachedDriveClient.read_failures`` is how a caller finds out: readers deep in
the tree (some in a vendored library) swallow a failed read on purpose, so one
bad file cannot sink a page. The client keeps the list, whoever swallows it.
"""
from __future__ import annotations

import logging

from apps.opps.drive_cache import CachedDriveClient
from apps.opps.drive_client import DriveUnreadable

log = logging.getLogger(__name__)

CODE = "drive_unreadable"
TITLE = "We couldn't read this from Google Drive"
DETAIL = (
    "We couldn't read this from Google Drive just now. This does not mean anything is "
    "missing or deleted. Try again in a few minutes. If it still doesn't load, tell the "
    "person who shared it with you."
)


def reading_client(workspace, *, bypass: bool = False) -> CachedDriveClient:
    """The client a read surface should use. No usable credential is a failure
    to read, not an empty workspace."""
    from apps.opps.drive_client import get_drive_client

    try:
        inner = get_drive_client(workspace=workspace)
    except Exception as exc:
        raise DriveUnreadable("no Drive client for this workspace") from exc
    return CachedDriveClient(inner, bypass=bypass)


def note_failure(where: str, exc: DriveUnreadable) -> None:
    """Record that somebody was told we could not read the whole answer."""
    log.error("Drive unreadable (%s): %s", where, exc, exc_info=exc)


def note_partial(where: str, client: CachedDriveClient) -> bool:
    """True, and one ERROR line, when any read through ``client`` failed."""
    if not client.read_failures:
        return False
    first = client.read_failures[0]
    log.error("Drive partly unreadable (%s): %d reads failed, first: %s",
              where, len(client.read_failures), first, exc_info=first)
    return True


def probe(workspace) -> bool:
    """Read the workspace's root folder, past the cache. Never raises.

    Called by the run clock (``apps/canopy/run_clock.py``), so an outage is
    recorded even when nobody has a page open."""
    from apps.opps import access

    root = access.resolve_ace_root_folder_id(workspace)
    if root is None:
        return True
    try:
        reading_client(workspace, bypass=True).list_files(root)
    except DriveUnreadable as exc:
        note_failure(f"probe, workspace {workspace.slug}", exc)
        return False
    return True
