# syntax=docker/dockerfile:1
# Pinned by release AND digest, not the floating `python:3.13-slim`: that tag
# silently moved from bookworm to trixie (Aug 2025), so what OS a rebuild ran on
# depended on the day it ran. Trixie is deliberate: it ships OpenSSL 3.5, the first that negotiates the post-quantum hybrid key
# exchange X25519MLKEM768, and Python's ssl module links the system libssl.
# Dependabot (docker ecosystem, .github/dependabot.yml) moves the digest.
FROM python:3.13-slim-trixie@sha256:168d3a5d10f2152f8e8d77b6843ac82c22a846cfefeef7afdf9aa630404e82a7

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    DJANGO_SETTINGS_MODULE=config.settings.connectlabs

# System dependencies: postgres client libs for psycopg, curl for healthchecks,
# git for cloning the ACE plugin, ffmpeg + Node.js for the video renderer.
# Node is pinned to an exact release, never just the setup_24.x channel: this RUN
# line is cached in the build cache, so a bare `nodejs` stays at whatever version
# the layer first saw, patched or not. Bump the version here to take a Node fix.
# ace-web runs no Claude process (runs execute on canopy), so the image carries
# no Claude CLI, no 1Password CLI and no MCP tooling.
RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential \
    libpq-dev \
    curl \
    ca-certificates \
    gnupg \
    git \
    # ffmpeg is the muxer the video-production render chain shells out to
    # at the end of `npm run render` (silent.mp4 + per-beat narration mp3s
    # → output.mp4). Without it the chain dies with "ffmpeg: not found"
    # after the heavy Remotion render — wasting 60+ seconds of work.
    ffmpeg \
    && curl -fsSL https://deb.nodesource.com/setup_24.x | bash - \
    && apt-get install -y --no-install-recommends nodejs=24.24.0-1nodesource1 \
    && rm -rf /var/lib/apt/lists/*

# The ACE plugin's files, read (never run) by the System Overview tab, the skill
# registry and run forking via ACE_PLUGIN_PATH. A real directory per version
# under /app/vendor/plugins/ace, with /app/vendor/ace symlinked to the current
# one so scripts/refresh-ace-plugin.sh can swap in a newer main at boot.
#
# Pinned to the ref passed in ACE_REF (build-backend.yml resolves this to the
# current HEAD SHA of the ACE repo, so Docker's layer cache busts whenever the
# remote branch moves — otherwise the cached clone would snapshot-freeze the
# plugin at whatever main was the first time this image was built).
ARG ACE_REF=main
RUN mkdir -p /app/vendor/plugins/ace \
    && git clone https://github.com/jjackson/ace.git /tmp/ace-clone \
    && cd /tmp/ace-clone \
    && git checkout ${ACE_REF} \
    && rm -rf .git \
    && ACE_VERSION="$(cat VERSION 2>/dev/null || echo vendored)" \
    && mv /tmp/ace-clone "/app/vendor/plugins/ace/${ACE_VERSION}" \
    && ln -s "/app/vendor/plugins/ace/${ACE_VERSION}" /app/vendor/ace

# System libraries headless Chromium needs (libnss3, libgbm, fonts, …). The
# video renderer's Remotion downloads its own Chromium into node_modules but
# relies on these being present. Only the libraries: no browser is installed.
# Pinned: `npx --yes` would otherwise fetch and run whatever version is latest.
ARG PLAYWRIGHT_VERSION=1.66.1
RUN cd /tmp && npx --yes "playwright@${PLAYWRIGHT_VERSION}" install-deps chromium \
    && rm -rf /var/lib/apt/lists/* /root/.npm

# Install uv for fast, reproducible dep installs.
COPY --from=ghcr.io/astral-sh/uv:0.13.13@sha256:b22461f453ec935bce4a4c3f81f6a0b108868936a28d19ba268187a561bb27af /uv /usr/local/bin/uv

WORKDIR /app

# Copy dep manifests first so Docker layer caching works.
COPY pyproject.toml uv.lock* ./

# Install deps from the lock file only (no source yet, no dev extras). No
# fallback to resolving pyproject.toml: a lock problem must fail the build,
# not quietly install unlocked versions.
RUN uv export --frozen --no-dev --no-emit-project > /tmp/requirements.txt && \
    uv pip install --system -r /tmp/requirements.txt

# Copy the rest of the project.
COPY . .

# Install the project itself (fast — deps already installed).
RUN uv pip install --system --no-deps -e .

# Install Node deps for the video-production renderer. The render chain
# (hydrate + render + build-clip-explorer) shells out to `npm run …`
# which imports yaml/zod/remotion/etc. via tsx. Without node_modules
# every render fails immediately with ERR_MODULE_NOT_FOUND.
#
# Heavy install (~hundreds of MB; Remotion bundles Chromium/Node bits)
# but it's a one-time cost cached by Docker layer caching on
# package.json + package-lock.json changes.
RUN cd /app/video-production/connect-videos \
    && npm ci --no-audit --no-fund

# Run collectstatic at build time so the image ships with the static
# manifest. Use placeholders for env vars that settings.base would otherwise
# require — the values don't affect collectstatic output.
RUN DJANGO_SECRET_KEY=build-time-placeholder \
    DJANGO_ALLOWED_HOSTS=build-time-placeholder \
    DATABASE_URL=sqlite:///tmp/build.db \
    DJANGO_SETTINGS_MODULE=config.settings.base \
    python manage.py collectstatic --noinput --clear

# Non-root user.
RUN useradd -m -u 1000 app \
    && chown -R app:app /app /home/app

COPY --chown=app:app docker-entrypoint.sh /app/docker-entrypoint.sh
# Refreshes the vendored ACE plugin to latest ACE main on container start (see
# scripts/refresh-ace-plugin.sh) so a plain deploy picks up plugin releases
# without an image rebuild. Invoked from docker-entrypoint.sh.
COPY --chown=app:app scripts/refresh-ace-plugin.sh /app/scripts/refresh-ace-plugin.sh

USER app

# Docker's USER directive does NOT auto-set HOME. Without this, processes
# started by the entrypoint (uvicorn, the plugin refresh, npm) may inherit
# HOME=/root or no HOME at all.
ENV HOME=/home/app

# Where the System Overview, skill registry and run forking read the ACE plugin.
ENV ACE_PLUGIN_PATH=/app/vendor/ace

# The commit this image is, for the errors it reports. Last, because it changes every build.
ARG APP_RELEASE=""
ENV APP_RELEASE=${APP_RELEASE}

EXPOSE 8000

ENTRYPOINT ["/app/docker-entrypoint.sh"]

# Production command — uvicorn ASGI server.
CMD ["uvicorn", "config.asgi:application", "--host", "0.0.0.0", "--port", "8000"]
