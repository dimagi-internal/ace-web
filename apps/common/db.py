"""Not holding a pooled database connection while waiting on something else."""
from __future__ import annotations

from django.db import connections


def release_pooled_connections() -> None:
    """Hand this thread's idle connections back to the pool.

    Production has 8 pooled connections per process (``config/settings/production.py``),
    and a request keeps the one it used until it ends. A request that then waits on a
    slow upstream starves every other request, the health check included, and ECS
    replaces a task whose health check fails. The next query checks one out again.

    Does nothing without a pool, or in a transaction, whose connection must stay.
    """
    for conn in connections.all(initialized_only=True):
        if conn.connection is None or not conn.settings_dict.get("OPTIONS", {}).get("pool"):
            continue
        if conn.in_atomic_block or not conn.get_autocommit():
            continue
        conn.close()
