"""Derive and persist `Session.cost_breakdown` for an existing session.

`recompute_cost_from_source` reads the session's transcript through the
transcript seam (`apps.ingest.sources.read_session_transcript` — the local
`IngestUpload` row, canopy's per-turn transcripts, or both composed) and writes
the aggregated breakdown. It is called when a canopy turn settles
(`apps/canopy/run_state.py`) and by `manage.py recompute_session_cost`.
Uploaded sessions get their initial breakdown from
`apps.ingest.api.process_ingest_upload`.
"""
from __future__ import annotations

import logging

log = logging.getLogger(__name__)


def recompute_cost_from_source(
    session, *, force_refresh: bool = False, force: bool = False
) -> dict:
    """Recompute `Session.cost_breakdown` from whatever the transcript source
    currently yields. **The only writer of `Session.cost_breakdown` on an
    existing session.** (`apps/ingest/api.py::process_ingest_upload` sets the
    initial value once, when it creates an uploaded session.)

    That is the invariant: with two writers, each one's idea of "the
    transcript" wins in turn, and a session that has run on both sides gets
    whichever half wrote last.

    Two refusals, guarding two different failure shapes:

      * **incomplete** — the read is a known prefix of the run (canopy
        unreachable, a refused encoding, an over-ceiling turn, a completed turn
        that came back empty). The resulting figure is SHORT, not smaller, so
        the ratchet below cannot see it. Do not persist it at all.
      * **smaller** — a session's cost only accumulates, so a lower figure means
        we read fewer bytes than last time. Keep the larger one.

    `force_refresh` bypasses the transcript cache; `force` bypasses the
    refuse-smaller ratchet (see `manage.py recompute_session_cost`). Neither is
    reachable from a normal read path.
    """
    from apps.ingest import cost_aggregator
    from apps.ingest.parser import parse_session_bytes
    from apps.ingest.sources import read_session_transcript

    read = read_session_transcript(session, force_refresh=force_refresh)
    if not read.raw:
        return {}
    if not read.complete:
        # Short, not smaller. Nothing downstream can tell the difference, so
        # the only safe move is to leave the last known-good figure alone.
        # `warning`: the seam already logged why, at the level the cause deserves.
        log.warning(
            "refusing to derive cost for session %s from an INCOMPLETE transcript "
            "(part of the run could not be read); keeping the stored figure",
            session.slug,
        )
        return session.cost_breakdown or {}
    _parsed, cost_events = parse_session_bytes(read.raw)
    try:
        breakdown = cost_aggregator.aggregate(cost_events)
    except Exception:  # noqa: BLE001 — analytics must never break a run
        log.exception("cost aggregator failed for canopy session %s", session.slug)
        return {}
    if not force and _would_under_report(session.cost_breakdown, breakdown):
        # A session's cost only ever accumulates. A newly-derived figure that is
        # SMALLER than the stored one therefore means we read fewer bytes than
        # last time — a truncated fetch, a lost local prefix, a partial cache.
        # Keep the larger number and say so loudly: an unchanged cost is
        # visible in the logs, a silently shrunken one is visible nowhere.
        log.error(
            "refusing to lower cost for session %s: stored totals %s, recomputed %s "
            "— the transcript source returned less than it did before. "
            "Override with `manage.py recompute_session_cost --slug %s --force`.",
            session.slug, session.cost_breakdown.get("totals"), breakdown.get("totals"),
            session.slug,
        )
        return session.cost_breakdown
    session.cost_breakdown = breakdown
    session.save(update_fields=["cost_breakdown", "updated_at"])
    return breakdown


def _billable_tokens(breakdown) -> int:
    totals = (breakdown or {}).get("totals") or {}
    return sum(
        int(totals.get(k, 0) or 0)
        for k in ("input_tokens", "output_tokens", "cache_creation_tokens", "cache_read_tokens")
    )


def _would_under_report(stored, fresh) -> bool:
    """True when overwriting `stored` with `fresh` would lower a run's cost."""
    if not stored or not (stored.get("totals") or {}):
        return False
    return _billable_tokens(fresh) < _billable_tokens(stored)
