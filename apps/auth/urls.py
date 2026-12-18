from django.conf import settings
from django.urls import path

from . import (
    cli_authorize_views,
    google_views,
    invite_views,
    mfa_adapter,
    oauth_views,
    password_views,
)

app_name = "auth"

# Mounted at /auth/ AHEAD of allauth's own URLconf (config/urls.py), which is mounted
# at /auth/ too: /auth/login/, /auth/password/reset/, /auth/2fa/, … are allauth's.
# A path here that allauth also has wins resolution; allauth's NAME still reverses
# to the same address.
urlpatterns = [
    # allauth's LoginView, plus the Connect and Google buttons (and allauth's
    # "account_login" reverses to this same path).
    path("login/", password_views.login, name="login"),
    # Sign-out is a POST (the SPA's user menu and the account pages submit a form);
    # a GET shows a confirm button. allauth's "account_logout" reverses here too.
    path("logout/", oauth_views.oauth_logout, name="logout"),
    # allauth's "set a password", behind a second factor enrolled first.
    path("password/set/", password_views.set_password, name="password_set"),
    # allauth.mfa's WebAuthn remove, refusing the last factor of a password account
    # (allauth's own view never asks the adapter).
    path("2fa/webauthn/keys/<int:pk>/remove/", mfa_adapter.remove_webauthn,
         name="remove_webauthn"),
    # Google sign-in (OIDC code + PKCE); 404 until GOOGLE_OAUTH_CLIENT_ID/SECRET are set.
    # The callback URL is registered in Google Cloud: never move it.
    path("google/initiate/", google_views.google_initiate, name="google_initiate"),
    path("google/callback/", google_views.google_callback, name="google_callback"),
    # The old address /auth/password/: change the password, or set the first one.
    path("password/", password_views.password_change, name="password_change"),
    path("account/", password_views.account, name="account"),
    # Public invite page: Connect, Google, or a new password account (allauth signup).
    path("invite/<str:token>/", invite_views.invite_page, name="invite"),
    path("invite/<str:token>/password/", password_views.invite_signup, name="invite_signup"),
    # Connect (CommCare) OAuth. The callback URL is registered with Connect: never move it.
    path("initiate/", oauth_views.oauth_initiate, name="initiate"),
    path("callback/", oauth_views.oauth_callback, name="callback"),
    path("me/", oauth_views.me, name="me"),
    path("cli/authorize/", cli_authorize_views.cli_authorize, name="cli_authorize"),
]

# token_urlpatterns removed — personal-token CRUD now lives at
# /api/tokens/ via apps/service_accounts/api.py.

# Dev-only test-login endpoint. The URL is only registered when BOTH
# ACE_ALLOW_TEST_LOGIN and DEBUG are True. In production.py / connectlabs.py
# DEBUG is False, so this append never runs and the route does not exist.
# See apps/auth/test_login_views.py for the rationale.
if getattr(settings, "ACE_ALLOW_TEST_LOGIN", False) and settings.DEBUG:
    from . import test_login_views

    urlpatterns.append(
        path("test-login/", test_login_views.test_login, name="test_login")
    )
