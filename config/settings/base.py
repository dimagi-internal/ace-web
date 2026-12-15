"""Shared Django settings for ace-web."""
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

import environ

BASE_DIR = Path(__file__).resolve().parent.parent.parent
env = environ.Env()
# Only read .env file if it exists. Production reads from process env only
# (Cloud Run + Secret Manager) — there is no .env file in the container.
if (BASE_DIR / ".env").exists():
    environ.Env.read_env(BASE_DIR / ".env")

# --- Core ---
SECRET_KEY = env("DJANGO_SECRET_KEY", default="dev-insecure-key-change-me")
# Field-level encryption key for ServiceAccount.credential_encrypted
# (apps/common/field_keys.py). Prod REQUIRES a dedicated key via
# ACE_FIELD_ENCRYPTION_KEY; dev/CI falls back to SECRET_KEY for ergonomics.
_explicit_field_key = env("ACE_FIELD_ENCRYPTION_KEY", default="")
if _explicit_field_key:
    FIELD_ENCRYPTION_KEY = _explicit_field_key.encode("utf-8")
else:
    FIELD_ENCRYPTION_KEY = SECRET_KEY.encode("utf-8")
# Older field keys, newest first, that still decrypt but never encrypt: how the field key
# rotates (apps/common/field_keys.py). Comma-separated in the environment.
FIELD_ENCRYPTION_KEY_FALLBACKS = [
    k.encode("utf-8") for k in env.list("ACE_FIELD_ENCRYPTION_KEY_FALLBACKS", default=[]) if k
]
DEBUG = env.bool("DJANGO_DEBUG", default=False)
# base.py default is empty so a misconfigured production deploy fails loudly
# instead of silently disabling Host header validation. development.py overrides
# this to ["*"] for local convenience.
ALLOWED_HOSTS = env.list("DJANGO_ALLOWED_HOSTS", default=[])

# URL path prefix — set to "/ace" in the labs deployment (and the prod-parity
# local docker-compose profile) so Django serves under /ace/*. None by default
# so a bare `./manage.py runserver` serves at root. Empty string is coerced to
# None because Django treats "" as a truthy path and generates URLs like
# "//api/health" (double slash).
FORCE_SCRIPT_NAME = env("FORCE_SCRIPT_NAME", default="") or None

# --- Apps ---
INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "channels",
    # Local apps
    "apps.common",
    "apps.auth.apps.AuthConfig",
    "apps.sessions.apps.SessionsConfig",
    "apps.opps.apps.OppsConfig",
    "apps.ingest.apps.IngestConfig",
    "apps.service_accounts.apps.ServiceAccountsConfig",
    "apps.system.apps.SystemConfig",
    "apps.workspaces.apps.WorkspacesConfig",
    "apps.activity.apps.ActivityConfig",
    "apps.mobile.apps.MobileConfig",
    "apps.videos.apps.VideosConfig",
    "apps.canopy",
    # The canopy SDK's host half (app label `canopy_host`): the single-use jti
    # table and the delegated-token table behind the host grant.
    "canopy_sdk.django",
    "apps.presence.apps.PresenceConfig",
]

AUTH_USER_MODEL = "ace_auth.User"

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "apps.common.logging_middleware.RequestIDMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "apps.auth.middleware.BearerTokenAuthMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "config.urls"
WSGI_APPLICATION = "config.wsgi.application"
ASGI_APPLICATION = "config.asgi.application"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "frontend" / "dist"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.debug",
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    },
]

# --- Database ---
DATABASES = {
    "default": env.db("DATABASE_URL", default="sqlite:///db.sqlite3"),
}

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# --- Channels ---
# channels-redis is the cross-process channel layer for WebSocket broadcasts.
# Local dev and AWS prod both point at a real Redis; tests override this
# back to InMemoryChannelLayer in config/settings/test.py for speed and
# isolation. See docs/learnings/channels-single-instance.md.
# REDIS_AUTH_TOKEN (a Secrets Manager secret, for the TLS+AUTH ElastiCache: connect-labs
# infra/redis-tls-migration.md) is spliced into the URL's password, so REDIS_URL itself
# stays plain environment (rediss://host:6379/2). Unset = the URL as given.
from config.redis_url import with_auth as _redis_with_auth  # noqa: E402

REDIS_URL = _redis_with_auth(
    env("REDIS_URL", default="redis://localhost:6379/0"), env("REDIS_AUTH_TOKEN", default="")
)
ACE_REDIS_URL = REDIS_URL
CHANNEL_LAYERS = {
    "default": {
        "BACKEND": "channels_redis.core.RedisChannelLayer",
        "CONFIG": {
            "hosts": [REDIS_URL],
        },
    },
}

# --- Cache ---
# Use the same Redis the Channel layer uses, on the NEXT db index so a
# cache flush doesn't blow away pub/sub state: /0 -> /1 in dev, and in labs
# (REDIS_URL ends /2 on the shared ElastiCache, where connect-labs owns /0
# and canopy-web /1) the cache is /3. Backing the Drive cache
# (apps/opps/drive_cache.py) with Redis (vs Django's default LocMem)
# means consecutive page loads survive uvicorn `--reload` in dev and
# any future multi-worker prod deploy.
#
# Falls back to LocMem when REDIS_URL is empty (test envs override this
# in config/settings/test.py anyway).


def _next_db_url(url: str) -> str:
    """`url` with its db index + 1 (no index means 0). A `?db=` query wins
    over the path in redis-py, so such a URL is left alone."""
    parts = urlsplit(url)
    if "db=" in parts.query:
        return url
    db = int(parts.path.strip("/") or 0)
    return urlunsplit(parts._replace(path=f"/{db + 1}"))


if REDIS_URL:
    _cache_url = _next_db_url(REDIS_URL)  # pyright: ignore[reportArgumentType]
    CACHES = {
        "default": {
            "BACKEND": "django.core.cache.backends.redis.RedisCache",
            "LOCATION": _cache_url,
            "TIMEOUT": 30,
        },
    }
else:
    CACHES = {
        "default": {
            "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
        },
    }

# Drive cache TTL — short enough that operator edits in Drive show up
# within ~30 s without a hard refresh, long enough that consecutive page
# loads land in single-digit ms. Pass ``?force=1`` on any opps endpoint
# to bypass and rebuild from Drive.
OPPS_DRIVE_CACHE_SECONDS = env.int("OPPS_DRIVE_CACHE_SECONDS", default=30)

# --- Static files (WhiteNoise) ---
STATIC_URL = "/static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
STATICFILES_DIRS = []
_frontend_dist = BASE_DIR / "frontend" / "dist"
if _frontend_dist.exists():
    STATICFILES_DIRS.append(_frontend_dist)
STATICFILES_STORAGE = "whitenoise.storage.CompressedManifestStaticFilesStorage"

# --- I18N ---
LANGUAGE_CODE = "en-us"
TIME_ZONE = "UTC"
USE_I18N = True
USE_TZ = True

# --- Connect OAuth (labs / AWS deployment) ---
CONNECT_PRODUCTION_URL = env("CONNECT_PRODUCTION_URL", default="https://connect.dimagi.com")
CONNECT_OAUTH_CLIENT_ID = env("CONNECT_OAUTH_CLIENT_ID", default="")
CONNECT_OAUTH_CLIENT_SECRET = env("CONNECT_OAUTH_CLIENT_SECRET", default="")
CONNECT_OAUTH_SCOPES = ["read", "openid"]

# Django auth wiring
LOGIN_URL = "/auth/login/"
LOGIN_REDIRECT_URL = "/"
LOGOUT_REDIRECT_URL = "/auth/login/"

# --- Passwords (email + password sign-in; docs/specs/2026-10-08-normal-login-design.md) ---
# Argon2 first so every NEW hash is Argon2; PBKDF2 stays listed so a hash made
# before this change still verifies (and is upgraded to Argon2 on next login).
PASSWORD_HASHERS = [
    "django.contrib.auth.hashers.Argon2PasswordHasher",
    "django.contrib.auth.hashers.PBKDF2PasswordHasher",
    "django.contrib.auth.hashers.PBKDF2SHA1PasswordHasher",
]
AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {
        "NAME": "django.contrib.auth.password_validation.MinimumLengthValidator",
        "OPTIONS": {"min_length": 12},
    },
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]
# A reset link is a password. One hour, not Django's three days.
PASSWORD_RESET_TIMEOUT = env.int("ACE_PASSWORD_RESET_TIMEOUT_SECONDS", default=3600)

# Password reset is a FLAG, off until outbound email exists. ace-web has no
# mail backend in prod (Django's default would try SMTP on localhost and fail
# every send), and a reset form that silently drops its email is worse than
# no form. Turn on only together with EMAIL_URL — see docs/auth.md.
ACE_PASSWORD_RESET_ENABLED = env.bool("ACE_PASSWORD_RESET_ENABLED", default=False)
# Outbound mail on labs goes through SES's API as the ECS task role — no keys.
# The shared task role already holds ses:SendEmail on the labs.connect.dimagi.com
# identity + the labs-jj-email configuration set (connect-labs
# infra/labs-email.yml, policy labs-ses-send), so the From address MUST be on
# that domain: SES refuses any other sender. The configuration set routes
# bounces/complaints to the labs-jj-email-events SNS topic.
ACE_EMAIL_ENABLED = env.bool("ACE_EMAIL_ENABLED", default=False)
ACE_SES_REGION = env("ACE_SES_REGION", default=env("AWS_REGION", default="us-east-1"))
ACE_SES_CONFIGURATION_SET = env("ACE_SES_CONFIGURATION_SET", default="labs-jj-email")
# e.g. EMAIL_URL=smtps://user:pass@email-smtp.us-east-1.amazonaws.com:465  (SES SMTP)
_email_url = env("EMAIL_URL", default="")
if ACE_EMAIL_ENABLED:
    INSTALLED_APPS += ["anymail"]
    EMAIL_BACKEND = "anymail.backends.amazon_ses.EmailBackend"
    ANYMAIL = {
        "AMAZON_SES_CLIENT_PARAMS": {"region_name": ACE_SES_REGION},
        "AMAZON_SES_CONFIGURATION_SET_NAME": ACE_SES_CONFIGURATION_SET,
    }
elif _email_url:
    EMAIL_CONFIG = env.email_url("EMAIL_URL")
    EMAIL_BACKEND = EMAIL_CONFIG["EMAIL_BACKEND"]
    EMAIL_HOST = EMAIL_CONFIG.get("EMAIL_HOST", "")
    EMAIL_PORT = EMAIL_CONFIG.get("EMAIL_PORT", 25)
    EMAIL_HOST_USER = EMAIL_CONFIG.get("EMAIL_HOST_USER", "")
    EMAIL_HOST_PASSWORD = EMAIL_CONFIG.get("EMAIL_HOST_PASSWORD", "")
    EMAIL_USE_TLS = EMAIL_CONFIG.get("EMAIL_USE_TLS", False)
    EMAIL_USE_SSL = EMAIL_CONFIG.get("EMAIL_USE_SSL", False)
else:
    # Nothing configured: fail LOUDLY into the log instead of trying SMTP.
    EMAIL_BACKEND = "django.core.mail.backends.console.EmailBackend"
DEFAULT_FROM_EMAIL = env(
    "DEFAULT_FROM_EMAIL",
    default="ACE <noreply@labs.connect.dimagi.com>" if ACE_EMAIL_ENABLED
    else "ace-web <ace@dimagi-ai.com>",
)

# Brute-force ceilings on the password endpoints (apps/common/rate_limit.py:
# fixed window on the cache, fails open). Per client address AND per target
# email, so rotating X-Forwarded-For does not unlock a single account.
ACE_LOGIN_RATE_LIMIT_IP = (30, 900)      # (attempts, window seconds)
ACE_LOGIN_RATE_LIMIT_EMAIL = (10, 900)
ACE_RESET_RATE_LIMIT_IP = (10, 3600)
ACE_RESET_RATE_LIMIT_EMAIL = (3, 3600)

# --- Google sign-in (OIDC code + PKCE) ---
# Both unset = the button is hidden and /auth/google/* 404s. See docs/auth.md
# for the one console step a human must do.
GOOGLE_OAUTH_CLIENT_ID = env("GOOGLE_OAUTH_CLIENT_ID", default="")
GOOGLE_OAUTH_CLIENT_SECRET = env("GOOGLE_OAUTH_CLIENT_SECRET", default="")

# ace-web does not run Claude: runs execute on canopy (CANOPY_RUN_EXECUTION
# below), and ace-web stores no one's Claude login.

# Top-level Drive folder that holds ACE opportunities. Default matches the
# ACE plugin convention.
ACE_DRIVE_ROOT_FOLDER_NAME = env("ACE_DRIVE_ROOT_FOLDER_NAME", default="ACE")
# Migration-only seed value for the founding workspace's Drive folder.
# Read by apps/workspaces/migrations/0002_seed_dimagi_team.py to populate
# the dimagi-team workspace once at bootstrap; not read at runtime.
# Per-workspace Drive folders are stored on Workspace.drive_root_folder_id
# (post-2026-04-27 multi-tenancy work). Empty default is safe — the
# migration skips the seed when this is unset.
ACE_DRIVE_ROOT_FOLDER_ID = env("ACE_DRIVE_ROOT_FOLDER_ID", default="")

# ACE plugin repo path — the System Overview tab reads skill definitions,
# agent definitions, and the artifact manifest from this directory.
# Also consumed by apps.opps.skills for the dynamic Workbench registry.
#
# In prod the Dockerfile vendors the plugin to /app/vendor/ace. In dev we
# default to BASE_DIR.parent/ace (the sibling-repo layout), but when
# ace-web is checked out inside a git-worktree tree (`.claude/worktrees/<x>`)
# the sibling-repo path doesn't resolve. Walk up looking for a real
# ace plugin dir before falling back.
_DEFAULT_PLUGIN_PATH = BASE_DIR.parent / "ace"
if not _DEFAULT_PLUGIN_PATH.is_dir():
    _candidate = BASE_DIR
    for _ in range(5):
        _candidate = _candidate.parent
        _maybe = _candidate / "ace"
        if _maybe.is_dir() and (_maybe / "agents").is_dir():
            _DEFAULT_PLUGIN_PATH = _maybe
            break
ACE_PLUGIN_PATH = env.str("ACE_PLUGIN_PATH", default=str(_DEFAULT_PLUGIN_PATH))

# --- Videos (clip-explorer) ---
# Root of the connect-videos Node project that ships the clip-explorer
# tooling. Django reads through to its programs/*.yaml and the generated
# out/clip-explorer/<slug>/ artifacts; renders shell out to its
# `npm run …` scripts. Default points at the bundled checkout under this
# repo; override in CI/sandbox setups via the env var.
ACE_VIDEOS_ROOT = env.str(
    "ACE_VIDEOS_ROOT",
    default=str(BASE_DIR / "video-production" / "connect-videos"),
)

# --- Google Drive service account ---
# SA JSON key for the shared ACE Drive (read/write on the Shared Drive
# the SA has been granted access to). The whole JSON blob lives as a
# single string — parsed by apps.opps.drive_client.get_drive_client at
# first use. Sourced from AWS Secrets Manager in prod, .env in dev.
# Empty default: opps views return a 500 with code="drive-not-configured".
ACE_DRIVE_SA_KEY_JSON = env("ACE_DRIVE_SA_KEY_JSON", default="")

# --- Chat subprocess back-channel ---
# Public-facing base URL of this ace-web deployment, including the
# /ace path prefix when one is in use. The chat subprocess gets this
# in its env (alongside a per-session PersonalToken) so the bundled
# ACE plugin can POST back for upload-transcript. Empty disables the
# staging — the plugin's smart-default then silently skips back-channel
# calls. Set in deploy/aws/ace-web.cfn.yaml for labs; defaults to the
# local docker-compose port for dev.
ACE_WEB_BASE_URL = env("ACE_WEB_BASE_URL", default="")

# --- Phase 3 dev-only test hooks ---
# Both settings default to False and are only True in development.py.
# They gate hooks that bypass real authentication and the real Claude CLI
# subprocess for automated Playwright E2E testing. See
# docs/learnings/playwright-test-hooks.md for the rationale.
#
# SECURITY: the test-login view must be impossible to reach in production.
# We belt-and-suspenders this three ways:
#   1. Defaults are False here.
#   2. development.py is the only settings module that sets them True.
#   3. The test-login view AND its URL registration additionally require
#      DEBUG=True, which production.py / connectlabs.py disable.
ACE_ALLOW_TEST_LOGIN = env.bool("ACE_ALLOW_TEST_LOGIN", default=False)

ACE_PUBLIC_BASE_URL = env("ACE_PUBLIC_BASE_URL",
                          default="https://labs.connect.dimagi.com/ace")

# --- canopy-web: hosted chat AND run execution -----------------------------------
# Server-side base for outbound calls.
CANOPY_BASE_URL = env("CANOPY_BASE_URL", default="")
# ace-web is a HOST SITE in canopy (Host sites, workspace `connect`).
# Everything it does there — a chat, a run, the background work that finishes a
# run — is done AS the person whose command it is carrying out (their canopy
# account, or their contact if they have none; apps/canopy/client.py::act_as).
# It signs a short-lived assertion per person with this PRIVATE key (PEM, a
# Secrets Manager entry — never committed); canopy verifies it against the public
# half ace-web publishes at /api/canopy/jwks. RSA-4096 (signs PS256) is what the
# crypto policy asks for; a legacy Ed25519 / P-256 key still works (EdDSA / ES256).
# `manage.py canopy_signing_key` makes one; docs/deploy.md § Rotating the canopy
# signing key is the order. CANOPY_APP_NAME is the site's name.
CANOPY_APP_NAME = env("CANOPY_APP_NAME", default="ace-web")
CANOPY_SIGNING_KEY = env("CANOPY_SIGNING_KEY", default="").replace("\\n", "\n")
# Who assertions are addressed to (canopy's EMBED_ASSERTION_AUDIENCE, which
# defaults to its own base URL). Empty = CANOPY_BASE_URL.
CANOPY_ASSERTION_AUDIENCE = env("CANOPY_ASSERTION_AUDIENCE", default="")

# Public halves of keys ace-web signed with recently, still published at
# /api/canopy/jwks while canopy's caches age out. Pipe-separated PEMs. Rotating
# without this refuses every assertion already in flight the moment the signer
# changes, which turns a rotation into a scheduled outage.
CANOPY_RETIRED_PUBLIC_KEYS = env("CANOPY_RETIRED_PUBLIC_KEYS", default="").replace("\\n", "\n")
# The JWS algorithms ace-web accepts on what canopy signs (its client assertion,
# DPoP proofs, statements) and on its own ID-JAGs: comma-separated, a subset of
# the canopy SDK's contract.GRANT_ALGORITHMS. Empty = all of them. Narrowed to
# "PS256" once canopy and ace-web have both moved to RSA keys.
CANOPY_ACCEPTED_JWS_ALGORITHMS = env.list("CANOPY_ACCEPTED_JWS_ALGORITHMS", default=[])
# Browser-facing base: canopy's own address on labs (https://canopy.dimagi.com,
# reached cross-origin with CORS), the vite proxy path in dev.
CANOPY_PUBLIC_BASE_URL = env("CANOPY_PUBLIC_BASE_URL", default="/canopy")
CANOPY_WORKSPACE = env("CANOPY_WORKSPACE", default="connect")
CANOPY_AGENT_SLUG = env("CANOPY_AGENT_SLUG", default="ace")

# --- canopy host grant (host grant contract v1, canopy SDK) -----------------------
# Lets a canopy agent call ace-web's MCP AS the signed-in visitor, limited to the
# read-only tools the visitor's PAGE maps to (apps/canopy/grant.py). ace-web
# issues an ID-JAG beside the visitor assertion; canopy redeems it at our token
# endpoint for a DPoP-bound token. OFF until CANOPY_CLIENT_ID is set: it is
# canopy's OAuth client id — the URL of its client metadata document, e.g.
# https://canopy.dimagi.com/oauth/client.json — and the ONE client
# allowed to redeem. The other three default from ACE_PUBLIC_BASE_URL.
CANOPY_CLIENT_ID = env("CANOPY_CLIENT_ID", default="")
CANOPY_GRANT_ISSUER = env("CANOPY_GRANT_ISSUER", default="")
CANOPY_GRANT_RESOURCE = env("CANOPY_GRANT_RESOURCE", default="")
CANOPY_GRANT_TOKEN_ENDPOINT = env("CANOPY_GRANT_TOKEN_ENDPOINT", default="")
# canopy's LIVE PROBE (apps/canopy/probe.py): canopy asks /api/canopy/oauth/probe
# for a real ID-JAG for ONE dedicated low-privilege principal and makes one real
# MCP read with it, on a schedule. Non-secret. Off by default; on in the deploy
# config (deploy/aws/ace-web.cfn.yaml). Even on, it stays 404 until the grant is
# on AND the probe principal exists (migration ace_workspaces.0010).
CANOPY_PROBE_ENABLED = env.bool("CANOPY_PROBE_ENABLED", default=False)
# The SDK's own setting, computed from the flat CANOPY_* settings above on every
# read (so override_settings on any of them reaches the SDK too).
from config.canopy_host import CanopyHostSettings  # noqa: E402

CANOPY_HOST = CanopyHostSettings()

# Run execution on canopy's harness (spec: canopy-web
# docs/superpowers/specs/2026-07-26-run-execution-convergence-design.md).
# OFF by default and it must stay off until a SESSION-CAPABLE canopy runner
# exists: with none online, every enqueued turn sits QUEUED forever, so
# flipping this on takes ACE runs from "works" to "nothing runs".
CANOPY_RUN_EXECUTION = env.bool("CANOPY_RUN_EXECUTION", default=False)
# Ceiling on a single turn transcript fetched from canopy. canopy's own per-turn
# cap is 100 MB; this is ace-web's defensive limit on what it will pull into a
# web worker's memory to re-derive cost/structure from.
CANOPY_TRANSCRIPT_MAX_BYTES = env.int("CANOPY_TRANSCRIPT_MAX_BYTES", default=64 * 1024 * 1024)

# Identities that are AGENTS acting for a human, not humans themselves. A run
# started by one of these carries `requested_by` (the human it is acting for) as
# attribution beside the truthful `initiated_by` (apps/opps/attribution.py). A
# human caller can only ever attribute a run to themselves. Comma-separated.
ACE_AGENT_IDENTITIES = env.list("ACE_AGENT_IDENTITIES", default=["ace@dimagi-ai.com"])

# Who, besides workspace owners and staff, may call the post-deploy sweep
# (POST /w/{ws}/sessions/resume-interrupted). The sweep dispatches every
# interrupted run AS ITS OWNER, so it is a system action, not a member action.
# Name the deploy PAT's user here if it is not an owner of the swept workspace.
# Comma-separated emails; empty by default.
ACE_RESUME_SWEEP_CALLERS = env.list("ACE_RESUME_SWEEP_CALLERS", default=[])

# --- Allowed email domains ---
# Empty list = allow any Connect-authenticated user. Workspace memberships
# are the actual access-control gate; the domain filter is preserved as a
# deployment safety knob (set to a non-empty list to revert to allow-listed
# signups).
ACE_ALLOWED_EMAIL_DOMAINS = env.list("ACE_ALLOWED_EMAIL_DOMAINS", default=[])

# --- Service Accounts ---
SERVICE_ACCOUNTS = {
    "PROVIDERS": {
        "google_sa": "apps.service_accounts.providers.GoogleSAProvider",
        "api_key": "apps.service_accounts.providers.ApiKeyProvider",
    },
    "BOOTSTRAP_FROM_ENV": {
        "ace-drive": {
            "credential_type": "google_sa",
            "env_var": "ACE_DRIVE_SA_KEY_JSON",
            "default_scopes": ["https://www.googleapis.com/auth/drive"],
        },
    },
}

# --- Logging ---
LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "handlers": {
        "console": {
            "class": "logging.StreamHandler",
        },
    },
    "root": {
        "handlers": ["console"],
        "level": env("ACE_LOG_LEVEL", default="INFO"),
    },
}

# Simulations: captures live in object storage, rows in Postgres
# (docs/specs/2026-12-09-simulation-first-class-storage.md). In AWS this is the
# labs media bucket — private; labs-jj-ecs-task-role (ace-web's task role too)
# holds s3:GetObject/PutObject on media/* (connect-labs infra/labs-media.yml).
# Unset → Django default storage, served through ace-web (dev, tests).
SIMULATION_ASSETS_BUCKET = env("SIMULATION_ASSETS_BUCKET", default="")
SIMULATION_ASSETS_PREFIX = env("SIMULATION_ASSETS_PREFIX", default="media/ace-web/simulations")
AWS_REGION = env("AWS_REGION", default="us-east-1")
