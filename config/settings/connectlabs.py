"""
Django settings for ace-web deployed to the connect-labs AWS environment.

Inherits production security settings but configures for:
- ALB TLS termination (no SSL redirect)
- /ace/ path prefix (FORCE_SCRIPT_NAME)
- tenant-unique session cookie name (avoids collisions with scout)
"""
from .production import *  # noqa: F401, F403

# ALB terminates TLS at the edge; the internal ALB -> nginx -> Django hop
# is plain HTTP. Tell Django to trust the X-Forwarded-Proto header (set
# by the ALB and preserved by nginx) so that `request.scheme` returns
# "https" for real client traffic and `request.build_absolute_uri()`
# produces https:// URLs. Critical for OAuth: without this, the callback
# URL is built as `http://labs.connect.dimagi.com/...` and the Connect
# OAuth app rejects it with redirect_uri_mismatch because the registered
# URL is https://.
SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")

# Don't redirect HTTP -> HTTPS at Django level — ALB handles it.
SECURE_SSL_REDIRECT = False

# ace-web is served under /ace/ path prefix on the ALB. The FORCE_SCRIPT_NAME
# setting itself is defined in base.py; we just override the default here.
FORCE_SCRIPT_NAME = env("FORCE_SCRIPT_NAME", default="/ace")  # noqa: F405

# LOGIN_URL needs no override here: base.py names it ("account_login"), and
# `resolve_url` reverses a name through FORCE_SCRIPT_NAME (/ace/auth/login/). A
# bare "/auth/login/" would land on a sibling tenant of labs.connect.dimagi.com.

# Tenant-unique session cookie to avoid collisions with scout / connect-labs
# on the shared labs.connect.dimagi.com domain.
SESSION_COOKIE_NAME = "sessionid_ace"
CSRF_COOKIE_NAME = "csrftoken_ace"

# CSRF trusted origin for POSTs from the ALB-fronted hostname.
# Without this, Django 4+/5 rejects all POST requests (including admin form
# submissions) with a 403 because the Origin header doesn't match the host.
CSRF_TRUSTED_ORIGINS = ["https://labs.connect.dimagi.com"]

# Path-scoped cookies so session state doesn't travel on requests to other
# tenants (scout, connect-labs) on the same labs.connect.dimagi.com hostname.
SESSION_COOKIE_PATH = "/ace/"
CSRF_COOKIE_PATH = "/ace/"

# ace-web's own static files, under its own prefix. Django never prefixes an
# absolute STATIC_URL with the script name, so the base "/static/" pointed every
# `{% static %}` at the labs ROOT — another tenant's files (the admin CSS only
# loaded because that tenant ships the same Django admin). allauth.mfa's WebAuthn
# scripts exist only here. nginx sends /ace/static/ to Django
# (frontend/nginx.prod.conf); WhiteNoise strips FORCE_SCRIPT_NAME back off.
STATIC_URL = "/ace/static/"
