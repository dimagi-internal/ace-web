#!/bin/bash
# Container entrypoint: refresh the vendored ACE plugin, start the DB TLS
# probe, then exec the CMD.
#
# ace-web runs no Claude process and holds no plugin credentials: runs execute
# on canopy runners (CANOPY_RUN_EXECUTION), which carry ACE's own vault. So
# nothing here writes keys or a .env for plugin tools.

set -e

# Refresh the vendored ACE plugin to the latest ACE main. The System Overview,
# skill registry and run forking read its files (ACE_PLUGIN_PATH); the plugin
# bumps several times a day but the image only rebuilds on ace-web's own
# merges — without this a plain deploy would keep showing a stale plugin.
# Fully fail-safe: the script always exits 0 and leaves the baked plugin in
# place on any error, and `|| true` guards against `set -e` regardless.
if [ -f /app/scripts/refresh-ace-plugin.sh ]; then
    bash /app/scripts/refresh-ace-plugin.sh || true
fi

# Would DB sslmode=verify-full work? For the web server only: one extra connection and one
# `DB_TLS_PROBE alias=... ok=...` line in CloudWatch. Backgrounded and `|| true`, so it never
# delays or fails the boot, and `exec` below still makes the server PID 1 (the finished probe
# is left as one zombie entry, which costs nothing). Step 2 of config/db_tls.py's rollout;
# delete once DB_SSLMODE=verify-full is live.
if [ "${1:-}" = "uvicorn" ]; then
    (python /app/manage.py db_tls_check --no-fail || true) &
fi

exec "$@"
