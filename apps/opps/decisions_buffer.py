"""Redis-backed shared edit buffer for multi-player decision editing.

Key: decisions:edits:{workspace}:{slug}:{run_id}  (each segment percent-encoded)
Shape: JSON dict of row_id -> {new_answer, editor_email, editor_name, edited_at}
TTL: 24 hours

The key carries the WORKSPACE because opp slugs are unique only within one:
two workspaces holding an opp of the same slug must never share a buffer,
since a decisions commit (`apps/opps/decision_overrides.py`) treats the
buffer as the authoritative edit set. Every reader and writer passes the
workspace slug first. Segments are percent-encoded so a ``:`` inside one
(workspace creation enforces no charset) cannot make two different
(workspace, slug, run) triples land on the same key.

Reusable pattern: any future multi-player feature can follow this
{feature}:edits:{context_key} shape with the same get/set/remove/clear API.
"""
from __future__ import annotations

import json
from datetime import UTC, datetime
from urllib.parse import quote

from django.core.cache import cache

_TTL_SECONDS = 86400  # 24 hours


def _seg(value: str) -> str:
    return quote(value or "", safe="")


def _key(workspace_slug: str, slug: str, run_id: str) -> str:
    if not workspace_slug:
        # An unscoped key is exactly the cross-workspace hole this module
        # closes; refuse rather than silently share one buffer.
        raise ValueError("decisions buffer needs a workspace slug")
    return f"decisions:edits:{_seg(workspace_slug)}:{_seg(slug)}:{_seg(run_id)}"


def get_edits(workspace_slug: str, slug: str, run_id: str) -> dict:
    raw = cache.get(_key(workspace_slug, slug, run_id))
    if raw is None:
        return {}
    if isinstance(raw, str):
        return json.loads(raw)
    return raw


def set_edit(workspace_slug: str, slug: str, run_id: str, *, row_id: str,
             new_answer: str, editor_email: str, editor_name: str,
             override_reasoning: str = "") -> None:
    edits = get_edits(workspace_slug, slug, run_id)
    edits[row_id] = {
        "new_answer": new_answer,
        "override_reasoning": override_reasoning,
        "editor_email": editor_email,
        "editor_name": editor_name,
        "edited_at": datetime.now(UTC).isoformat(),
    }
    cache.set(_key(workspace_slug, slug, run_id), json.dumps(edits),
              timeout=_TTL_SECONDS)


def remove_edit(workspace_slug: str, slug: str, run_id: str, *, row_id: str) -> None:
    edits = get_edits(workspace_slug, slug, run_id)
    if row_id not in edits:
        return
    del edits[row_id]
    key = _key(workspace_slug, slug, run_id)
    if edits:
        cache.set(key, json.dumps(edits), timeout=_TTL_SECONDS)
    else:
        cache.delete(key)


def clear_edits(workspace_slug: str, slug: str, run_id: str) -> None:
    cache.delete(_key(workspace_slug, slug, run_id))
