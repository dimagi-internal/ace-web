"""Operational health probes surfaced via ``GET /api/system/version``.

ace-web#636: headless seeded runs once died silently because nothing
surfaced a broken container boot where operators look. This exposes the
container's ``op inject`` outcome so the iterate loop / doctor can gate
on it.
"""

from __future__ import annotations


def env_inject_health() -> dict:
    """Return ``{status, error}`` from the entrypoint's op-inject status file.

    ``docker-entrypoint.sh`` writes ``ok`` / ``failed`` / ``skipped`` (plus
    detail lines) to the status file at container start. No file (local dev,
    pre-upgrade tasks) → ``unknown``.
    """
    from django.conf import settings

    path = getattr(settings, "ACE_OP_INJECT_STATUS_PATH", "/tmp/op-inject.status")
    try:
        with open(path) as f:
            content = f.read(2000)
    except OSError:
        return {"status": "unknown", "error": None}
    first, _, rest = content.partition("\n")
    status = first.strip() or "unknown"
    detail = rest.strip() or None
    return {"status": status, "error": detail if status == "failed" else None}
