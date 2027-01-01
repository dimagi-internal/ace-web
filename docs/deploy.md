# Deploying and running ace-web

ace-web runs on AWS ECS Fargate as a tenant of the shared connect-labs
infrastructure (ALB, RDS, ElastiCache, VPC) behind `labs.connect.dimagi.com/ace`.
Start at `deploy/aws/ace-web.cfn.yaml` (what runs), `deploy/aws/README.md` (the
stack in one page) and `.github/workflows/deploy-ace-web-labs.yml` (how it
ships). This doc also owns local dev, the merge process and observability.

## What runs

- **Account / region:** `858923557655`, `us-east-1`; cluster `labs-jj-cluster`,
  service `labs-jj-ace-web`, `DesiredCount: 1`, 1 vCPU / 2 GB per task.
- **Task:** two containers — `api` (Django + Channels under uvicorn, port 8000)
  and `web` (nginx serving the Vite bundle on port 3000 and reverse-proxying
  `/ace/api/`, `/ace/auth/`, `/ace/admin/`, `/ace/static/`, `/ace/ws/` and the
  OAuth well-known paths to the api container). The ALB targets nginx, not the
  api.
- **ALB:** listener rule `/ace/*` (priority 20) plus a rule for the OAuth
  discovery documents at the host root
  (`/.well-known/oauth-{authorization-server,protected-resource}/ace…`,
  priority 19). Listener priorities are unique per listener — the values are
  load-bearing. Health check: `/ace/api/health` (public, no auth).
- **Database:** shared RDS Postgres, database `ace_web`, TLS verified
  (`DB_SSLMODE=verify-full`, `config/db_tls.py`).
- **Redis:** shared ElastiCache, `REDIS_URL` = DB index **2** (channel layer
  for cross-task WebSocket broadcast, presence, render busy-keys); the Django
  cache takes index **3** (`config/settings/base.py`). connect-labs uses /0 and
  canopy-web /1; a new tenant takes the next free pair.
- **Secrets:** AWS Secrets Manager, referenced by ARN in the task definition.
  Rotating a secret's *value* needs no deploy, only new tasks.
- **Logs:** CloudWatch `/ecs/labs-jj-ace-web`, 30-day retention, separate
  streams for `api` and `web`.
- **Auth:** see [architecture/auth.md](architecture/auth.md).
- **Runs** (ACE `/ace:run`, chat turns) execute on canopy's runners, not in
  this container (`CANOPY_RUN_EXECUTION=true`): the image has no Claude CLI, no
  1Password CLI and holds no plugin credentials.

### Any task serves any browser

One task runs, so a crash is a short outage until ECS starts another. Every
deploy still overlaps two (minimum healthy 100%, maximum 200%): the old task
serves until the new one is healthy. Target-group stickiness is **off**
(`stickiness.enabled: "false"`, stated rather than deleted because
CloudFormation leaves a removed attribute at its last value), and live updates
go through the Redis channel layer. **Any new in-process state must be safe
across tasks** — keep shared state in Redis or Postgres.

## CloudFormation owns the running configuration

The `ace-web` stack (`deploy/aws/ace-web.cfn.yaml`) owns the task definition,
service, target group, both listener rules and the log group, and is their
only writer. Environment variables, secret ARNs, CPU/memory and container
definitions all live in that file and reach the service on the next deploy;
there is no second place to change them.

What the CI deploy role (`github-actions-ace-web-deploy`) **cannot** write, so a
*change* to it needs an admin running `aws cloudformation deploy` with the
command below before the next CI deploy (an unchanged resource costs the
pipeline nothing):

- the **log group** (no `logs:PutRetentionPolicy`);
- either **listener rule** (per-app deploy roles deliberately cannot write
  listener rules — a role that could add one could route another app's paths to
  itself);
- deleting old **task-definition revisions** (no
  `ecs:DeregisterTaskDefinition`), which is why the task definition is
  `UpdateReplacePolicy: Retain` — without it every deploy waits minutes on
  deletes that always fail.

The stack is not split into a bootstrap stack and an app stack; that split
would move the admin-only resources out of the pipeline's stack.

## First-time setup

1. From an admin shell in account `858923557655`, run
   `deploy/aws/one-time-setup.sh`. It creates only what the stack does not own:
   the ECR repositories (`labs-jj-ace-web`, `labs-jj-ace-web-frontend`), the
   Secrets Manager entries (prompts for values) and the execution/task IAM
   roles. It is not idempotent.
2. Create the `ace_web` database on the shared RDS instance
   (`CREATE DATABASE ace_web;`).
3. Create the stack:

```bash
aws cloudformation deploy --stack-name ace-web \
  --template-file deploy/aws/ace-web.cfn.yaml \
  --capabilities CAPABILITY_IAM --parameter-overrides ImageTag=<tag>
```

| Input | How to get it |
|---|---|
| Django secret key | `python -c 'import secrets; print(secrets.token_urlsafe(50))'` |
| `DATABASE_URL` | Shared RDS endpoint + database `ace_web` |
| `REDIS_URL` | `redis://<elasticache-primary-endpoint>:6379/2` |
| Connect OAuth client id + secret | Connect admin → OAuth applications, callback `https://labs.connect.dimagi.com/ace/auth/callback/` |
| VPC / listener ARN / subnets / security group | `aws ec2 describe-vpcs`, `aws elbv2 describe-listeners --load-balancer-arn <labs-alb-arn>`; subnets and SG match the `LABS_SUBNET` / `LABS_SECURITY_GROUP` GitHub secrets |

A new secret's ARN in the template needs the 6-character suffix Secrets
Manager appends on create:
`aws secretsmanager describe-secret --secret-id <name> --query ARN --output text`.
The execution role's policy covers `labs-jj-ace-web-*`.

Create a secret before the template names it: a task definition that references a
missing secret cannot start.

### Google Drive service account

Every Drive read/write (opps, videos, templates, library) uses one shared
service account. Its key JSON lives in secret
`labs-jj-ace-web-drive-sa-key-json` and reaches the api container as
`ACE_DRIVE_SA_KEY_JSON`; `apps/opps/drive_client.py::get_drive_client` builds
the client once per process. The account sees only what the Shared Drive's
ACLs grant it — removing it from the Shared Drive breaks every Drive surface
with opaque 403s. An empty or unparseable key fails opps requests loudly
(`drive-not-configured`); that is a deploy bug, not a user state.

Rotation:

1. Generate a new key for the same account in the GCP console.
2. `aws secretsmanager put-secret-value --secret-id labs-jj-ace-web-drive-sa-key-json --secret-string file://new-key.json`
3. Start new tasks (a deploy, or `aws ecs update-service --force-new-deployment`
   — same task definition, so no stack drift). A running process keeps its
   cached client until it exits.
4. Revoke the old key in GCP and delete the local JSON.

## Deploy workflow

Actions → **Deploy to Labs (AWS)** → Run workflow (manual only), or
`gh workflow run deploy-ace-web-labs.yml --ref main -f run_migrations=true`.
Set `run_migrations: true` on schema-changing deploys. Deploys are serialized,
never cancelled mid-flight.

1. **Guard:** refuses any ref but `main`, and refuses a SHA that is no longer
   `main`'s tip (a dispatch pins the SHA at dispatch time, so a queued deploy
   would otherwise ship pre-merge code or roll prod backwards). Re-dispatch to
   pick up the current tip.
2. **Build** backend and frontend images inline, tagged
   `<sha>-r<run_id>` (ECR tags are immutable, and the backend bakes the ACE
   plugin's current `main` at build time via `ACE_REF`, so two deploys of one
   commit are different images). A re-run reuses what an earlier attempt
   pushed.
3. **Migrate** (if requested) as a one-off Fargate task on a throwaway task
   definition cloned from the live one with the new images — new code against
   the current schema, before traffic moves. CloudFormation rolls task
   definition and service atomically, so this is the only seam to migrate in.
4. **`aws cloudformation deploy … ImageTag=<tag>`** — CFN registers the task
   definition and does a rolling replace with a deployment circuit breaker.
5. **Resume** (separate job, `labs` environment): POSTs
   `/api/w/<ws>/sessions/resume-interrupted` and then `…/continue-ended`
   (`apps/sessions/api.py::resume_interrupted`, `::continue_ended`) with the
   `ACE_WEB_DEPLOY_PAT` secret (a PAT whose user owns the workspace, is staff,
   or is in `ACE_RESUME_SWEEP_CALLERS`) against `ACE_WEB_RESUME_URL`.
   Warn-only: a failure here never fails the deploy.
   Between deploys ace-web runs the continue sweep itself every 10 minutes
   (`apps/canopy/run_clock.py`).

`build-backend.yml` / `build-frontend.yml` additionally rebuild `:latest` on
every merge touching their paths (including `video-production/**` for the
backend, because the renderer is bundled into that image); a deploy does not
depend on them.

### Deploys and long-running runs

Runs execute on canopy, so replacing ace-web's tasks does not kill them — don't
hold a deploy for an in-flight run. Drive state (`run_state.yaml`) is the
durable record of run progress; a run that did stall resumes from it with
`/ace:run <opp>/<run-id>`, which continues at the first non-`complete` phase.

### ACE plugin: vendored, refreshed on boot

The backend image bakes ACE's plugin files at `/app/vendor/plugins/ace/<version>/`
with `/app/vendor/ace` (`ACE_PLUGIN_PATH`) symlinked to it. The System Overview
(`apps/system/`), the skill registry and run forking **read** these files; they
are never run, so there is no `npm install` for them.

Because ACE bumps several times a day and ace-web rebuilds only on its own
deploys, `docker-entrypoint.sh` runs `scripts/refresh-ace-plugin.sh` at every
container start: it shallow-clones ACE `main` and, if `VERSION` differs, swaps
the new tree in and repoints the symlink. Each task refreshes its own ephemeral
layer (no shared volume, safe with >1 task). It is fail-safe — any error keeps
the baked plugin — and `ACE_PLUGIN_AUTO_UPDATE=false` disables it. The System
Overview's "update available" banner (`apps/system/version.py`) compares
against the same `main` `VERSION` the refresh clones, so it clears once a
refreshed task serves.

## Rollback

Redeploy the previous commit, or apply the template with the older image tag:

```bash
aws cloudformation deploy --stack-name ace-web \
  --template-file deploy/aws/ace-web.cfn.yaml \
  --capabilities CAPABILITY_IAM --parameter-overrides ImageTag=<previous-tag>
```

**Never roll back with `aws ecs update-service --task-definition <old-rev>`**:
it reads as stack drift, and the next `cloudformation deploy` — anyone's —
silently puts the service back on the template's definition. If the schema
changed too, roll code back first; a reverse migration is a separate,
deliberate step.

Verify a value reached the running service, and that the stack has not drifted:
see `deploy/aws/README.md` § Verifying a deploy did what you think.

## Rotating the canopy signing key

`CANOPY_SIGNING_KEY` (secret `ace-web/canopy-signing-key`) signs every visitor
assertion and ID-JAG ace-web sends canopy; the algorithm follows the key
(RSA-4096 → `PS256`). canopy reads ace-web's
public keys from `/ace/api/canopy/jwks`, so nothing changes on canopy's side.
The fleet-wide order is canopy-web `docs/runbooks/jws-signing-keys.md`.

1. **Code that verifies the new algorithm is deployed** on both sides.
2. **New key in, old public key kept.**
   ```bash
   .venv/bin/python manage.py canopy_signing_key --out /tmp/ace-canopy.pem   # prints the public PEM + kid
   AWS_PROFILE=labs aws secretsmanager get-secret-value --secret-id ace-web/canopy-signing-key \
       --query SecretString --output text | sed 's/\\n/\n/g' | openssl pkey -pubout   # the OLD public PEM
   ```
   Add the old public PEM to the task definition's `Environment` in
   `deploy/aws/ace-web.cfn.yaml` as `CANOPY_RETIRED_PUBLIC_KEYS` (one line,
   newlines written `\n`; a public key is not a secret) and merge. Then:
   ```bash
   AWS_PROFILE=labs aws secretsmanager put-secret-value --secret-id ace-web/canopy-signing-key \
       --secret-string file:///tmp/ace-canopy.pem && rm /tmp/ace-canopy.pem
   ```
3. **Deploy.** Check `https://labs.connect.dimagi.com/ace/api/canopy/jwks` lists
   the new key first and the old one after it, and open one chat.
4. **After the window** (an hour: canopy caches a site's keys ten minutes, an
   assertion lives a minute) remove `CANOPY_RETIRED_PUBLIC_KEYS` from the
   template. Only once canopy-web's own keys are RSA too, also set
   `CANOPY_ACCEPTED_JWS_ALGORITHMS=PS256` — before that, ace-web would refuse
   canopy's EdDSA client assertion and every host grant. Deploy.

Undo before step 4: put the old private key back in the secret and deploy; its
public half is still published. Current state: the key is RSA-4096, no retired
key is published, and `CANOPY_ACCEPTED_JWS_ALGORITHMS=PS256` is set.

## ALB → nginx → Django: HTTPS and Host

The ALB terminates TLS; the hops behind it are plain HTTP. Four pieces keep
Django seeing the real scheme and an allowed host — tests cannot catch a
mistake here, it only shows against the real ALB:

1. `config/settings/connectlabs.py` sets
   `SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")`. Carry it to
   any new prod settings module; without it OAuth builds `http://` callback
   URLs that Connect rejects.
2. `frontend/nginx.prod.conf` forwards the ALB's `X-Forwarded-Proto` via the
   `$real_scheme` map — never `$scheme`, which is the internal `http`.
3. Every proxy block sets `Host $backend_host` (and `X-Forwarded-Host $host`):
   ALB health checks arrive with `Host: <private-ip>`, which `ALLOWED_HOSTS`
   rejects.
4. **Every** `location … proxy_pass` block carries that full header set; copy
   it when adding one.

Cookies are renamed (`sessionid_ace`, `csrftoken_ace`) and path-scoped to
`/ace/` so they don't collide with other tenants on the shared domain, and
`CSRF_TRUSTED_ORIGINS` includes `https://labs.connect.dimagi.com`.

### WebSocket proxy path

Live sockets: `/ace/ws/w/<workspace>/opps/<slug>/[runs/<run>/]` (opp workbench,
`apps/opps/routing.py`) and `/ace/ws/presence/` (`apps/presence/routing.py`).
nginx's `/ace/ws/` block upgrades the connection, strips `/ace` via the
trailing slash on `proxy_pass http://127.0.0.1:8000/ws/;`, and raises read/send
timeouts to 3600s for idle presence sockets. The strip is required because
`FORCE_SCRIPT_NAME=/ace` only affects HTTP URL reversing; Channels routes
register bare `ws/…`. Without it the handshake falls through to the SPA
catch-all. The Vite dev proxy (`frontend/vite.config.ts`) and the e2e ASGI
wrapper (`config/asgi_e2e.py`) do the same strip.

## Observability

- Structured JSON logs to stdout (`config/settings/production.py` `LOGGING`,
  inherited by `connectlabs.py`) → CloudWatch Logs Insights.
  `apps/common/logging_middleware.py::RequestIDMiddleware` stamps every record
  with a `request_id` (honouring an inbound `X-Request-ID`) and echoes it in
  the response.
- No distributed tracing, no alarms, no Sentry — log real failures at ERROR so
  they are findable.
- ECS service metrics in the AWS console.
- **Post-deploy probe:** `LABS_TOKEN=… uv run --extra walkthrough python
  scripts/qa/labs_probe.py` walks every UI surface and cross-checks the OpenAPI
  schema for dead endpoints; see [qa/e2e-probe.md](qa/e2e-probe.md). Run it
  after a deploy, and before tightening any endpoint's auth.

## Merging to main

- The `main protection` ruleset requires `pytest + ruff`,
  `schemathesis contract tests` and `basedpyright`, with
  **`strict_required_status_checks_policy: true`** — a branch must be up to
  date with `main` to merge.
- Squash, merge-commit and rebase merges are all enabled. **Strict is what
  makes squash safe**: GitHub squash does not 3-way merge, so a squash from a
  branch that hasn't pulled an intervening merge silently drops that merge's
  commits while its PR still shows "Merged". Don't turn strict off while squash
  is on. Check: `gh api repos/dimagi-internal/ace-web/rulesets/<id> --jq
  '[.rules[]|select(.type=="required_status_checks")|.parameters.strict_required_status_checks_policy]'`.
  To test whether a merged PR's commit is really on `main`:
  `git merge-base --is-ancestor <mergeCommit> origin/main`. Recover a dropped
  PR by re-implementing it on current `main`, not by cherry-picking from the
  stale branch.
- Not required, so run them yourself: the frontend job (`bun run test`,
  `bunx tsc -b` — see [architecture/frontend.md](architecture/frontend.md)) and
  the Playwright `e2e.yml` job (advisory).
- `regen-openapi.yml` fails a PR whose API change didn't commit a regenerated
  `frontend/src/api/generated.ts`.

## Local development

```bash
docker compose up
```

- App at `http://localhost:8001/ace/` (host port 8001 so it coexists with other
  Django servers on 8000; `ACE_WEB_HOST_PORT` overrides). Postgres on
  `localhost:5434`, Redis on `localhost:6380`. Backend edits under `apps/` and
  `config/` hot-reload. The `/ace` prefix is on by default
  (`FORCE_SCRIPT_NAME`, override to empty in `.env`).
- Frontend HMR: `cd frontend && bun run dev` → `http://localhost:5173/ace/`.
  Otherwise run `cd frontend && bun run build` after frontend edits (compose
  mounts the built bundle).
- Prod-parity (nginx sidecar + real bundle): `docker compose --profile
  prod-parity up`, then `http://localhost:3000/ace/`.
- To iterate on the ACE plugin, copy `docker-compose.override.yml.example` and
  bind-mount a host plugin checkout over `/app/vendor/ace`.
- **Python env (once per worktree, required before tests/lint)** — `.venv` is
  gitignored, and a bare `pytest`/`ruff` resolves to a global interpreter
  missing project deps:
  ```bash
  uv venv --python=3.11 .venv
  uv pip install --python .venv/bin/python -e ".[dev]"
  ```
- Tests: `.venv/bin/pytest -v` (in-memory SQLite, no Postgres). Lint:
  `.venv/bin/ruff check .` (`line-length=100`, `target=py311`, rules
  `E,F,W,I,UP,B`). Typecheck: `basedpyright`.
- Test-login: `POST /auth/test-login/` logs in any email without OAuth, for
  scripted smoke tests and Playwright. Its URL is registered only when **both**
  `ACE_ALLOW_TEST_LOGIN` and `DEBUG` are true (`apps/auth/urls.py`), and
  `production.py` / `connectlabs.py` inherit `DEBUG=False`, so it cannot be
  enabled in production.

## Troubleshooting

- **503 from the ALB** — no healthy targets. Check the `api` stream in
  CloudWatch; usually `DJANGO_SECRET_KEY` / `DATABASE_URL` misconfiguration or
  a failed migration.
- **Health check failing** — the ALB hits `/ace/api/health` through nginx on
  port 3000. Reproduce with the prod-parity profile and confirm the endpoint is
  still public.
- **OAuth callback loop** — the Connect OAuth app's callback must be exactly
  `https://labs.connect.dimagi.com/ace/auth/callback/`, and the
  `CONNECT_OAUTH_CLIENT_*` secrets must match Connect admin.
- **CSRF failures / admin POST 403** — check the renamed cookies and
  `CSRF_TRUSTED_ORIGINS` (`config/settings/connectlabs.py`).
- **Migrations not applied** — the deploy needs `run_migrations=true`;
  migrations run before the rolling deploy.
- **Opps return `drive-not-configured`** — the Drive SA secret is empty or
  unparseable.

Incremental cost is small (shared ALB/RDS/ElastiCache/VPC; only task CPU/memory
and ECR storage are ace-web's).
