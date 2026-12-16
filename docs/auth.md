# Sign-in: what is configured, and what a human still has to do

Design: `docs/specs/2026-10-08-normal-login-design.md`. Admission rule:
`apps/auth/login_gate.py`. Shared sign-in path: `apps/auth/identity.py`.
Password + second factor: django-allauth, the same design as canopy-web — see
"Password sign-in and the second factor" below.

| Method | Works out of the box? | Needs |
|---|---|---|
| Email + password + second factor | Yes | Users get a password from an invite or from Django admin; outbound mail (reset link, mailbox code) |
| Sign in with Connect | Yes (unchanged) | existing `CONNECT_OAUTH_*` secrets |
| Sign in with Google | Yes on labs — reuses canopy-web's Google OAuth client | The redirect URI below registered on that client |
| Password reset by email | Yes, always on (allauth) | Outbound mail — on labs, the SES mail below |
| Security key / passkey as a second factor | Yes on labs | `ACE_WEBAUTHN_RP_ID=labs.connect.dimagi.com` (in the task definition) |

## Password sign-in and the second factor

allauth (`allauth.account` + `allauth.mfa`) is mounted at `/auth/`, so the
addresses people already use are allauth's: `/auth/login/`,
`/auth/password/reset/`, `/auth/2fa/` (two-step sign-in). The rules, each with
its code and its test in `apps/auth/tests/test_password_login.py`:

* **Every password sign-in passes the same admission gate** as Google and
  Connect (`allauth_adapter.AceAccountAdapter.pre_login` → `identity.admit`);
  an inactive account is refused.
* **A password is never enough.** After the password, a person with an
  authenticator app or security key is asked for it; a person with none is
  signed in but can reach only `/auth/2fa/` (enrol), re-authentication and
  sign-out until they enrol one. The API answers such a session 403
  `{"error": "mfa_required"}`, WebSockets refuse it, the admin and
  `/auth/cli/authorize/` refuse it (`apps/auth/mfa_enforcement.py`). Second
  factors: an authenticator app (TOTP) with recovery codes, or a security key /
  passkey (WebAuthn) — never an emailed code, no "trust this browser", no
  passkey-only sign-in.
* **Google and Connect sessions are exempt** (the provider holds the factor) —
  but a Google/Connect user who also has a password still needs the factor when
  signing in with the password.
* **Bearer tokens are untouched** (agents keep working), but a token cannot
  mint another token at `/auth/cli/authorize/` nor open the admin.
* **Reset** never signs anyone in, never skips the factor, answers the same for
  unknown addresses, and mails only an account that already has a password.
* **Accounts come from invites**: the invite page's "Create a password account"
  → allauth signup for exactly the invite's address → a code mailed there,
  typed into the same browser → enrol a factor → accept the invite in the app.
  An invite never sets a password on an existing account.
* **A password always keeps a factor behind it**: adding a password needs a
  factor first; the last authenticator of a password account can't be removed.
* **Changing** a password or factor needs a fresh proof: the password, a
  factor, or signing in again with Google / Connect (a sign-in in the last five
  minutes counts).
* **Rate limits** (`ACCOUNT_RATE_LIMITS`) key on the real client address behind
  the ALB (`rate_limit.client_ip`) and on the email; wrong second-factor codes
  spend the same per-user limit.

### Locked out (lost phone and recovery codes)

Django admin → Users → select the person → action **"Reset two-step sign-in
(locked-out user)"**. It removes their authenticators and recovery codes; their
next password sign-in enrols from scratch. Every reset is an `MfaEvent` row
(admin → "Mfa events") naming the admin, as is every enrolment and removal.
(allauth.mfa's own "Authenticators" admin works too.)

### Agents (hal@, ada@)

Agents use bearer tokens, which are untouched. To mint a NEW token in a browser
(`/ace:ace-web-pat-mint` → `/auth/cli/authorize/`) a password sign-in now needs
the agent's second factor, so either enrol an authenticator for the agent's
account (and keep its secret with the agent's credentials), or skip the browser:
`python manage.py mint_personal_token --email <agent> --label <label>` on the
deployment (see that command's docstring).

## Google sign-in

**Labs reuses canopy-web's OAuth client** (GCP project `270508200508`, client
`270508200508-osh2en6m7u25j015qtempgn3sdgoi00c`; consent screen **External**,
publishing status **In production**, so any Google account can authenticate).
`deploy/aws/ace-web.cfn.yaml` reads canopy-web's secrets
`canopy-web/google-oauth-client-id` and `canopy-web/google-oauth-client-secret`;
the execution role's `canopy-web/*` read grant already covers them. Who may
actually sign in is still decided by `apps/auth/identity.py` (allowed domains,
invites, memberships), not by Google.

The one console requirement: that client's **Authorized redirect URIs** must
include `https://labs.connect.dimagi.com/ace/auth/google/callback/`. Without it,
Google shows `redirect_uri_mismatch` after the button is clicked.

### Setting up a separate client instead (e.g. another deployment)

1. **Google Cloud Console → APIs & Services → Credentials → Create OAuth client
   ID → Web application**, in a Dimagi-owned project. Authorized redirect URI:
   `https://labs.connect.dimagi.com/ace/auth/google/callback/` (plus
   `http://localhost:8000/ace/auth/google/callback/` for local dev). Configure
   the OAuth consent screen as **External** if partners use non-Google-Workspace
   addresses (Internal would admit only Dimagi's Workspace). Scopes are the
   non-sensitive `openid email profile`; no Google verification review needed.
2. Store the client id and secret in AWS Secrets Manager
   (account `858923557655`, `us-east-1`), e.g. `ace-web/google-oauth-client-id`
   and `ace-web/google-oauth-client-secret`.
3. In `deploy/aws/ace-web.cfn.yaml` add to the `Secrets:` list of the `api`
   container (alphabetical, next to `DJANGO_SECRET_KEY`):
   ```yaml
   - Name: GOOGLE_OAUTH_CLIENT_ID
     ValueFrom: "arn:aws:secretsmanager:us-east-1:858923557655:secret:<full ARN incl. suffix>"
   - Name: GOOGLE_OAUTH_CLIENT_SECRET
     ValueFrom: "arn:aws:secretsmanager:us-east-1:858923557655:secret:<full ARN incl. suffix>"
   ```
   The task execution role needs `secretsmanager:GetSecretValue` on them (the
   existing `ace-web/*` policy may already cover it). **Create the secrets
   first**: a task definition that names a missing secret fails to start.
   Then deploy through the standard pipeline. The Google button appears
   automatically once both values are set.

## Outbound email

Labs sends mail through SES's API as the ECS task role — no SMTP credentials.
`ACE_EMAIL_ENABLED=true` (set in `deploy/aws/ace-web.cfn.yaml`) selects
django-anymail's SES backend. The task role `labs-jj-ecs-task-role` already
holds `ses:SendEmail` on the `labs.connect.dimagi.com` identity and the
`labs-jj-email` configuration set (connect-labs `infra/labs-email.yml`, policy
`labs-ses-send`), so the sender must be on that domain:
`DEFAULT_FROM_EMAIL=ACE <noreply@labs.connect.dimagi.com>`. Any other From is
refused by SES. Bounces and complaints reach the `labs-jj-email-events` SNS
topic through the configuration set.

What sends today: **workspace invites**. Creating an invite emails its accept
link (Reply-To: the inviter), and **Resend** on a pending invite emails the
same link again with a fresh 14-day expiry. A failed send never fails the
invite — the settings page then shows the link to copy instead.

## Password mail (reset, mailbox code, security notices)

allauth sends it through the same mail backend: on labs the SES mail above.
What it may send is an explicit allowlist (`allauth_adapter.SENT_MAIL`): a reset
link (only to an account that already has a password), the mailbox code at
signup, and notices when a password or factor changes. Anything else allauth
would send is suppressed and logged. Links in it are built from the request's
host, so they read `https://labs.connect.dimagi.com/ace/auth/...`. Locally,
with no mail configured, mail prints to the console. (`ACE_PASSWORD_RESET_ENABLED`
is gone: reset is part of allauth and always on.)

## Giving an agent (hal@, ada@) a token without HQ

Create the user in Django admin (`/ace/admin/ace_auth/user/add/`) with a password
— its domain is admitted by `ACE_ALLOWED_EMAIL_DOMAINS` — then either sign in
as it once to enrol a second factor and run `/ace:ace-web-pat-mint`, or mint
server-side with `manage.py mint_personal_token` (see "Agents" above).

## Operating notes

* Un-invited outsiders are refused by every method with the same message. To
  cut someone off, remove their last workspace membership (and any pending
  invite); a password does not keep them in.
* Brute-force limits live in the cache (Redis in prod).
