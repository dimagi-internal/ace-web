# Sign-in, second factor, bearer tokens and machine credentials

How a person or an agent proves who they are to ace-web, who is let in, and what a
session or token may then do. Start reading at `apps/auth/identity.py` (the shared
sign-in path), `apps/auth/login_gate.py` (who is admitted) and
`apps/auth/mfa_enforcement.py` (what an unfinished password session may reach).
What a signed-in person may see is a workspace question: `docs/architecture/workspaces.md`.

## Three doors, one path behind them

| Door | Proof of identity | Code |
|---|---|---|
| Email + password, **always with a second factor** | django-allauth (`allauth.account` + `allauth.mfa`) | `apps/auth/allauth_adapter.py`, `password_views.py`, `mfa_enforcement.py`, `mfa_adapter.py` |
| Sign in with Google | hand-rolled OIDC code + PKCE | `apps/auth/google_oauth.py`, `google_views.py` |
| Sign in with Connect (CommCare) | Connect OAuth + PKCE | `apps/auth/oauth.py`, `oauth_views.py` |

Each door only proves identity. Everything after that lives once, in
`apps/auth/identity.py`:

1. `identity.admit` — the admission gate (`login_gate.admission_rule`).
2. `identity.resolve_user` — one `User` per person, matched by email
   case-insensitively, whichever door they used first. Call `admit` first: a refused
   outsider must leave no row behind.
3. `identity.start_session` — `django.contrib.auth.login` (rotates the session key;
   refuses an inactive user, which `login()` itself does not), then for Google/Connect
   an allauth `"socialaccount"` authentication record (`record_authentication`).

`identity.sign_in` chains the three for Google and Connect. The password door is
allauth's own login; its adapter (`AceAccountAdapter.pre_login`) calls the same
`identity.admit` on **every** password sign-in. **Never reimplement admission,
linking or session start in a door's view**; a fourth door writes its proof and calls
these. *Enforced:* `apps/auth/tests/test_admission_parity.py` runs every admission rule
through all three real views; `apps/auth/tests/test_password_login.py` holds every
second-factor rule.

Routing: `apps/auth/urls.py` is mounted at `/auth/` **ahead of** `allauth.urls`
(`config/urls.py`), so it wins on `login/`, `logout/`, `password/set/` and the
WebAuthn remove; `/auth/login/`, `/auth/password/reset/`, `/auth/2fa/` are otherwise
allauth's. `LOGIN_URL` / `LOGIN_REDIRECT_URL` / `LOGOUT_REDIRECT_URL`
(`config/settings/base.py`) are URL **names**, not paths: `resolve_url` reverses a name
through the `/ace` script prefix, and a bare path would land on another tenant's app.
Google's and Connect's callback URLs are registered in Google Cloud and Connect —
**never move them**.

Every auth page shares one shell, `apps/auth/templates/auth/base.html` (the SPA's
neutral tokens; Connect's blue for its button; no card under 480px). allauth's pages reach
it through `allauth/layouts/base.html` and render forms and buttons through the
`allauth/elements/` overrides; fields go through `auth/_field.html` + the `ace_input`
filter (`apps/auth/templatetags/ace_auth.py`), and `auth/_enhance.html` adds the password
show/hide toggle, the busy submit button and Copy buttons. The sign-in page: Connect
(the main action), Google per Google's branding (white, full-colour G), one line telling
staff to use them, then the email form with a dark submit and "you'll need an invite".

## Admission: who may sign in

`login_gate.admission_rule(email)` admits, in order: `"open"` (empty
`ACE_ALLOWED_EMAIL_DOMAINS` — dev), `"domain"` (an allowlisted domain), `"invite"` (a
pending `WorkspaceInvite` — not accepted, revoked or expired), `"membership"` (any
`WorkspaceMembership`). Emails compare lower-cased; it runs before any `User` row is
created, for all three doors.

- **The membership rule is load-bearing.** Accepting an invite uses it up, so without
  it an invited partner signs in exactly once. Removing someone's last membership (and
  any pending invite) is how an outsider is cut off; a password does not keep them in.
- Un-invited outsiders get the same message from every door
  (`identity.not_admitted_message`).
- Admission never puts anyone in a workspace — there is no join-by-domain
  (`apps/auth/tests/test_admission_parity.py::test_domain_admission_joins_no_workspace`).
- "Signed in" no longer means "Dimagi". Anything internal-only asks
  `login_gate.is_internal(user)` (staff, or an allowlisted-domain email): workspace
  creation (`apps/workspaces/api.py::post_workspace`), the system overview
  (`apps/system/api.py`). Instance-wide writes ask `apps/api/deps.py::require_write_global`
  (staff or an `@dimagi-ai.com` automation account, `apps/common/auth_views.py::_can_write_global`).

### No open signup

A password account is made only (a) from an invite —
`/auth/invite/<token>/password/` (`password_views.invite_signup`) → allauth signup with
the address fixed to the invite's (`forms.InviteSignupForm`,
`AceAccountAdapter.is_open_for_signup`), mailbox proved by a **code typed into the same
browser** (`ACCOUNT_EMAIL_VERIFICATION_BY_CODE_ENABLED`) — or (b) by an admin in Django
admin. A link would let the mailbox owner confirm someone else's signup, and an invite
token is no proof (the workspace's admins can read it). **An invite never sets a
password on an existing account** (takeover guard: `identity.account_exists`). The
invite itself is then accepted in the SPA (`/invite/<token>`;
`apps/auth/invite_views.py::invite_entry` sends anonymous visitors to the public invite
page). An existing user adds a password, or Google, from `/auth/account/`.

### Allowlisted domains: Google, never a password

An address on an allowlisted domain (on labs: @dimagi.com, @dimagi-ai.com,
@dimagi-associate.com — `deploy/aws/ace-web.cfn.yaml`) is the organisation's own, so it
signs in through the organisation's Google Workspace (or Connect). A password would be
a door around that check (`login_gate.must_sign_in_with_google`; canopy-web parity).
Tests: `apps/auth/tests/test_allowlisted_domains.py`.

- The invite page offers Google and Connect only; the password-signup link redirects
  back there.
- "Set a password" (`/auth/password/set/`, `/auth/password/`) answers 403 with the same
  explanation (`login_gate.use_google_message`).
- A password set earlier is **kept, not deleted, but never opens a session**:
  `AceAccountAdapter.pre_login` answers with a page offering Google and Connect; an
  older password session is signed out on its next request
  (`mfa_enforcement.is_refused_password_session`); no reset mail is sent. Lift the rule
  and those passwords work again.
- **Only while Google is configured** (`google_oauth.is_configured`): with no Google
  door, refusing the password would lock people out. With no allowlist, nothing here
  applies.
- **Google must be Workspace-issued.** For an allowlisted address the ID token's `hd`
  claim must name an allowlisted domain (`login_gate.google_account_vouches_for`,
  checked in `google_views.google_callback` before linking or creating any row).
  Anyone who can receive mail at the address can register a *consumer* Google account
  for it; only the domain's admin can make one that carries `hd`. Invited partners on
  other domains need no `hd`.

## The password door and its second factor

allauth does sign-in, reset, mailbox verification and password change; allauth.mfa
does the factor. Do NOT hand-roll TOTP, recovery codes, reset tokens or pending-login
state in ace-web — allauth maintains that security code and canopy-web runs the same
design. Settings and the reason for each: `config/settings/base.py` (the
"allauth" block).

- **A password is never enough.** A person with a factor is asked for it at sign-in. A
  person with none is signed in but confined by
  `mfa_enforcement.SecondFactorRequiredMiddleware` to `/auth/2fa/` (enrol),
  re-authentication and sign-out; an API call gets 403 `{"error": "mfa_required"}`;
  a WebSocket is refused (`apps/common/channels_auth.py`); the admin refuses it
  (`apps/auth/admin_access.py`); `/auth/cli/authorize/` refuses it. The decision is
  read from allauth's session authentication records
  (`mfa_enforcement.session_needs_second_factor`) — the *last* primary sign-in, never
  a re-authentication.
- Factors: an authenticator app (TOTP) with recovery codes, or a security key / passkey
  (WebAuthn). Never an emailed code (the inbox is the reset channel — the same factor
  as the password), no "trust this browser", no passkey-only sign-in
  (`MFA_PASSKEY_LOGIN_ENABLED`, `MFA_TRUST_ENABLED`).
- **Google and Connect sessions are exempt** — the provider holds the factor; the
  `"socialaccount"` record from `identity.start_session` is what says so. A
  Google/Connect user who also has a password still needs the factor when signing in
  with the password. Re-authenticating with a password inside a Google session leaves
  it a Google session.
- **A password always keeps a factor behind it.** Adding a password needs a factor
  first (`password_views.set_password`) — otherwise whoever first signs in with the
  password enrols *their* authenticator. The last TOTP **or WebAuthn** factor of a
  password account can't be removed (`mfa_adapter.AceMFAAdapter.can_delete_authenticator`);
  allauth's WebAuthn remove view never asks the adapter, so
  `mfa_adapter.remove_webauthn` is mounted ahead of it.
- **Changing** a password or factor needs fresh proof: the password, a factor, or a
  sign-in through any door in the last few minutes
  (`AceAccountAdapter.is_reauthentication_required` / `get_reauthentication_methods`,
  which add "sign in with Google/Connect again").
- **Reset** never signs anyone in (`ACCOUNT_LOGIN_ON_PASSWORD_RESET = False`), never
  skips the factor, answers identically for unknown addresses
  (`ACCOUNT_PREVENT_ENUMERATION`), and mails only an account that already has a
  usable password (`AceAccountAdapter.send_password_reset_mail`). Reset links last one
  hour (`PASSWORD_RESET_TIMEOUT`).
- **Rate limits** (`ACCOUNT_RATE_LIMITS`, in the default cache — Redis on labs) key on
  the real client behind the ALB via `AceAccountAdapter.get_client_ip` →
  `apps/common/rate_limit.py::client_ip`, the **one** X-Forwarded-For reader (it trusts the
  entry `TRUSTED_PROXY_HOPS` from the right: the ALB's, before nginx's), and on the email; allauth's REMOTE_ADDR would make every per-IP limit one global limit.
  Wrong factor codes spend the same per-user limit.
- Redirects stay on this host (`AceAccountAdapter.is_safe_url` trusts only the request's
  host, not every `ALLOWED_HOSTS` entry).
- Password sessions opened before allauth (`ace_login_method="password"`, no allauth
  records) can never be finished and are signed out once
  (`mfa_enforcement.is_legacy_password_session`). Don't remove that check while such
  sessions can exist.
- Hashing: Argon2 first, PBKDF2 kept so older hashes verify and upgrade
  (`PASSWORD_HASHERS`); stock validators, minimum length 12.

**Admin.** `/admin/login/` has no password form: it redirects to the one sign-in page,
and the admin opens only to an active staff user with a complete **browser** session
(Google, Connect, or password + factor) — never a bearer token or a session traded for
one (`apps/auth/admin_access.py::has_permission`, installed in `config/urls.py`). A staff
account must itself be admitted.

**Locked out** (lost phone and recovery codes): Django admin → Users → action
**"Reset two-step sign-in (locked-out user)"** (`apps/auth/admin.py::UserAdmin.reset_two_step`).
Every reset, enrolment and removal is an `MfaEvent` row
(`apps/auth/models.py::MfaEvent`, written only by `apps/auth/mfa_audit.py`) naming the
actor; it survives the account.

## Google sign-in

Protocol only in `google_oauth.py`; policy in `identity.py`. Checked, not trusted to
TLS: state (constant-time compare, single-use session entry), PKCE S256, RS256
signature against Google's JWKS, `iss`, `aud`, `exp`, `nonce`, `email_verified`
(required), and `hd` for allowlisted addresses. Hidden, and `/auth/google/*` 404s, until
`GOOGLE_OAUTH_CLIENT_ID` and `GOOGLE_OAUTH_CLIENT_SECRET` are both set.

Linking (`/auth/google/initiate/?mode=link` from `/auth/account/`): the Google email must
be verified and equal the account's email; a Google `sub` already on another user, or a
different `sub` already on this one, is refused — never silently replaced
(`google_views._link`, `identity.resolve_user` → `LinkError`). Only a *verified* email
may reach `resolve_user` from Google: matching on an unverified one would hand the
account to whoever typed it. A Google/Connect sign-in also marks the account's allauth
`EmailAddress` verified and drops a password nobody proved the mailbox for
(`identity.ensure_verified_email`), so the provider-proved owner never inherits a
password a stranger set through an abandoned signup.

`User.google_sub` is UNIQUE and nullable: store NULL, never `""` (two empty strings
collide). `UserManager.create_user` coerces (`google_sub or None`); any new
user-creation path must too. Regression test:
`apps/auth/tests/test_models.py::test_two_users_without_google_sub_can_coexist`.

**Labs reuses canopy-web's Google OAuth client** (GCP project `270508200508`, consent
screen External / In production); `deploy/aws/ace-web.cfn.yaml` reads canopy-web's
secrets `canopy-web/google-oauth-client-id` / `-secret`, which the execution role's
`canopy-web/*` grant covers. Who may sign in is still `identity.py`'s decision, not
Google's. The one console requirement: the client's **Authorized redirect URIs** must
include `https://labs.connect.dimagi.com/ace/auth/google/callback/` (else Google shows
`redirect_uri_mismatch`).

A separate client (another deployment): a **Web application** client in a Dimagi GCP
project, consent screen **External** (partners use non-Workspace addresses), scopes
`openid email profile`; store id + secret in Secrets Manager (`858923557655`,
`us-east-1`) **before** naming them in the `api` container's `Secrets:` — a task
definition naming a missing secret fails to start.

## Connect (CommCare) sign-in

`oauth_views.oauth_initiate` / `oauth_callback`, with PKCE and a session `state`.
Connect's token introspection returns an empty `email` for HQ-linked accounts, so the
flow requests `openid` (`CONNECT_OAUTH_SCOPES`) and reads the email from `/o/userinfo/`
(`oauth.fetch_userinfo`), falling back to Connect's user API. The token-exchange POST
must carry `response_type=token`: without it Connect's token endpoint tries to sign a
JWT ID token, has no OIDC signing key for this app, and 500s. The Connect access token
is kept in the session (`labs_oauth`), never in the database. The post-login target,
when `next` is missing or off-host, is `identity.default_next_url()`
(`FORCE_SCRIPT_NAME + "/"`, shared with Google's callback): on the shared ALB a bare `/`
routes to a different app.

A partner invited to a Connect org should sign in with "Log in with CommCare HQ" before
accepting the Connect invite: accepting first gives them a Connect password account,
and HQ sign-in then fails for them.

## Sessions and cookies

On labs ace-web shares `labs.connect.dimagi.com` with other apps, so its cookies are
tenant-unique and path-scoped: `sessionid_ace` / `csrftoken_ace` on `/ace/`
(`config/settings/connectlabs.py`). `AUTH_USER_MODEL = "ace_auth.User"`; login name is
the email, case-insensitive (`UserManager.get_by_natural_key` — two rows differing
only by case are ambiguous and refused).

Sign-out (`/auth/logout/`) is POST-only with a CSRF token; a GET renders a confirm button.
The SPA's menu submits a form (`frontend/src/api/auth.ts::signOut`).

`apps/auth/test_login_views.py` is a dev-only Playwright login: its URL registers only
when `ACE_ALLOW_TEST_LOGIN` **and** `DEBUG` are true, and the view re-checks both. Keep
all three guards; production settings set `DEBUG=False`.

## Bearer tokens (`PersonalToken`)

Scripted callers and agents send `Authorization: Bearer $ACE_WEB_PAT_TOKEN`. A token
belongs to the human (or agent account) that authorized it, not to `ace@dimagi-ai.com`.
Only the sha256 hash is stored; the raw value is shown once; `PersonalToken.lookup`
filters revoked and expired tokens, and tokens of a deactivated user, **in the query**, so
every caller gets the check
(`apps/auth/models.py::PersonalToken`).

Where a token authenticates:
- Ninja API routes: `apps/api/auth.py::DjangoSessionAuth` (Bearer first, then session;
  Bearer skips CSRF — stateless). A Bearer it accepts is stamped
  `request.auth_method = "bearer"` too, even beside a session cookie.
- Django page routes: `apps/auth/middleware.py::BearerTokenAuthMiddleware` stamps
  `request.user` **and `request.auth_method = "bearer"`** — the fact the second-factor
  rule, the admin and the CLI mint page read. Set it only when a token actually
  authenticated (a junk header beside a cookie is not a bearer request). A DB
  `OperationalError` there returns a retryable 503 problem, not a 500.
- WebSockets: `apps/common/channels_auth.py::AceSessionAuthMiddleware` (cookie first,
  then Bearer). Browsers can't set WS headers, so `POST /api/auth/pat-to-session`
  (`apps/auth/api.py::pat_to_session`) trades a Bearer for a session cookie (used by
  `e2e/smoke`, `scripts/qa/*`, `tools/walkthrough/`). That session is a **token
  session**, not a sign-in: it drops whatever the cookie held before and is marked
  `mfa_enforcement.PAT_SESSION_KEY`. Any later real sign-in in that browser
  un-marks it (`clear_pat_session`, on `user_logged_in`). Don't rebuild a Bearer-PAT
  walkthrough against canopy's chat socket: it drives another service's execution and
  tests the wrong thing.

**A token cannot mint a token.** A bearer request and a token session both carry only a
token's authority (`mfa_enforcement.acts_by_token`): they use the app and the API, but
`POST /api/tokens` answers 403 problem+json, `/auth/cli/authorize/` answers 403 and the
admin stays closed. Otherwise one leaked token could make itself permanent. Listing
and revoking (`GET` / `DELETE /api/tokens`) stay open to a token: neither widens what
it can do. Tests: `apps/auth/tests/test_token_limits.py`.

Minting:
- `/ace:ace-web-pat-mint` → `/auth/cli/authorize/` (`cli_authorize_views.cli_authorize`),
  a gh-style loopback flow. It requires a complete **browser** session (refuses a
  token and an unfinished password session) and only an `http://` loopback
  callback on an unprivileged port with no userinfo (`_validate_callback`).
- The Settings page → `POST /api/tokens` (`apps/service_accounts/api.py`), from a
  complete browser session; `/api/tokens` also lists and revokes the caller's own
  tokens.
- Server-side: `python manage.py mint_personal_token --email … --label … [--rotate]
  [--create-user]` (`apps/auth/management/commands/mint_personal_token.py`); store the
  printed token in the secret manager.

**A token session lives only as long as its token.** `pat-to-session` accepts only a
Bearer caller (a cookie alone gets 401) and records the token's id in the session
(`mfa_enforcement.PAT_SESSION_TOKEN_KEY`). On every request such a session serves,
`mfa_enforcement.PatSessionRevocationMiddleware` (right after
`AuthenticationMiddleware`, before the bearer middleware) checks that token by primary
key — not revoked, not expired, still the session's user's — and otherwise flushes the
session: the request continues anonymous (API → 401 problem+json, page → sign-in), or
as the Bearer header's user if it carries a working one. The WebSocket handshake
applies the same check (`channels_auth._resolve_user_sync`, `pat_session_is_dead`)
and gets no user. A token session with no recorded token is ended the same way.
Revoking a leaked token is therefore enough; browser sign-ins are unaffected. Tests:
`apps/auth/tests/test_token_limits.py`, `apps/common/tests/test_channels_auth.py`.

**Agents (hal@, ada@ on @dimagi-ai.com)** are on an allowlisted domain, so they never
use a password. Create the user in Django admin with no password, then either sign in
as it with its own Google Workspace account (`hd=dimagi-ai.com`) and run
`/ace:ace-web-pat-mint`, or mint server-side with `mint_personal_token`.

**Nova has no ace-web sign-in**: no Nova OAuth flow, stored credential, preflight or
health probe. Runs execute on canopy runners, which reach Nova with ACE's vault key;
don't add an ace-web-side Nova credential. ace-web likewise stores no one's Claude
login.

## Service accounts (machine credentials)

`apps/service_accounts/` holds non-human credentials (the `ace-drive` Google SA used for
workspace Drive folders). Every use goes through
`apps/service_accounts/registry.py::get_credentials`: it refuses an inactive account,
requested scopes beyond the account's (or the grant's) scopes, and `on_behalf_of`
impersonation without a live matching `ImpersonationGrant` (exact email or `*@domain`),
and writes an `AccessLog` row for each use. `ace-drive` bootstraps from
`ACE_DRIVE_SA_KEY_JSON` (`SERVICE_ACCOUNTS` in `config/settings/base.py`). Credentials
are Fernet-encrypted under `FIELD_ENCRYPTION_KEY`, **not** `SECRET_KEY`, so rotating the
session-signing key can't destroy them; rotation steps are in
`apps/common/field_keys.py`'s docstring (production refuses to start without
`ACE_FIELD_ENCRYPTION_KEY`, `config/settings/production.py`).

## Outbound email

On labs, mail goes through SES's API as the ECS task role — no SMTP credentials.
`ACE_EMAIL_ENABLED=true` selects django-anymail's SES backend. The shared task role
holds `ses:SendEmail` only on the `labs.connect.dimagi.com` identity and the
`labs-jj-email` configuration set (connect-labs `infra/labs-email.yml`, policy
`labs-ses-send`), so **From must be `@labs.connect.dimagi.com`**
(`DEFAULT_FROM_EMAIL=ACE <noreply@labs.connect.dimagi.com>`); SES refuses any other
sender. Bounces and complaints reach the `labs-jj-email-events` SNS topic. Locally, with
nothing configured, mail prints to the console.

What sends:
- **Workspace invites** — on create and on **Resend** (fresh 14-day expiry), Reply-To
  the inviter (`apps/workspaces/invite_email.py`). A failed send never fails the invite;
  the settings page then shows the link to copy.
- **allauth's password mail**, only what `allauth_adapter.SENT_MAIL` lists: reset link,
  mailbox code at signup, and notices when a password or factor changes. Anything else
  allauth would send is suppressed and logged — a new allauth message fails closed.
  Links are built from the request host (`https://labs.connect.dimagi.com/ace/auth/…`).

## What a human configures

Connect OAuth secrets; the Google redirect URI (above); outbound mail (above);
`ACE_ALLOWED_EMAIL_DOMAINS`; and `ACE_WEBAUTHN_RP_ID=labs.connect.dimagi.com` in
`deploy/aws/ace-web.cfn.yaml` — a security key is bound to the RP ID for good, so it is
a setting, never the Host header (`mfa_adapter.AceMFAAdapter.get_public_key_credential_rp_entity`).
