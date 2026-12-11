# Deploying ace-web to AWS (connect-labs tenant)

ace-web is deployed as a tenant service behind the `labs.connect.dimagi.com`
ALB on AWS ECS Fargate, reusing the shared connect-labs infrastructure
(RDS, ElastiCache, ALB, VPC). The deployment pattern mirrors
[scout-jjackson](/Users/jjackson/emdash-projects/scout-jjackson)'s.

## Architecture

- **Cloud:** AWS account `858923557655`, region `us-east-1`
- **Compute:** ECS Fargate task in cluster `labs-jj-cluster`
- **Task layout:** two containers in one task — `api` (Django + uvicorn on
  port 8000) and `web` (nginx serving the Vite bundle on port 3000,
  reverse-proxying `/ace/api/*`, `/ace/auth/*`, `/ace/admin/*`,
  `/ace/static/*`, and `/ace/ws/*` to localhost:8000)
- **Load balancer:** shared labs ALB with a listener rule routing `/ace/*`
  to the ace-web target group
- **Database:** shared RDS Postgres instance, database `ace_web`
- **Cache/Redis:** shared ElastiCache — Phase 3 uses this for the
  `RedisChannelLayer` (cross-task WebSocket broadcast) and presence HASH
  storage. Sourced via the `REDIS_URL` secret (see below)
- **Secrets:** AWS Secrets Manager under the `ace-web/` prefix
- **Logs:** CloudWatch Logs group `/ecs/labs-jj-ace-web`, 30-day retention
  (`RetentionInDays` on the stack's `LogGroup`). The CI deploy role cannot
  change it (no `logs:PutRetentionPolicy`), so an edit to the log group is
  applied by an admin with the stack command below, before the next CI deploy
- **Auth:** email + password, Sign in with Google, Sign in with CommCare (Connect OAuth + PKCE), all behind one invite-only admission gate — see [auth.md](auth.md)
- **Deploy:** GitHub Actions `.github/workflows/deploy-ace-web-labs.yml` (manual
  `workflow_dispatch` trigger)

## First-time setup

Two steps, in order.

**1.** Run `deploy/aws/one-time-setup.sh` from an AWS-authenticated shell in
account `858923557655`. It creates only what CloudFormation does *not* own:

- ECR repos (`labs-jj-ace-web`, `labs-jj-ace-web-frontend`)
- Secrets Manager entries (prompts for values)
- IAM execution and task roles

**2.** Create the stack, which owns everything else — task definition, ECS
service, ALB target group (health check `/ace/api/health`), listener rule
routing `/ace/*`, and the CloudWatch log group:

```bash
aws cloudformation deploy --stack-name ace-web \
  --template-file deploy/aws/ace-web.cfn.yaml \
  --capabilities CAPABILITY_IAM --parameter-overrides ImageTag=<sha>
```

You will be prompted for:

| Input | How to get it |
|---|---|
| Django secret key | `python -c 'import secrets; print(secrets.token_urlsafe(50))'` |
| `DATABASE_URL` | Shared RDS endpoint + the new `ace_web` database name |
| `REDIS_URL` | Shared ElastiCache primary endpoint: `redis://<endpoint>:6379/2` (see "Phase 3 Redis setup" below) |
| Connect OAuth client id + secret | Register at https://connect.dimagi.com/admin/oauth2_provider/application/ with callback `https://labs.connect.dimagi.com/ace/auth/callback/` |
| VPC ID | `aws ec2 describe-vpcs --region us-east-1` |
| ALB listener ARN | `aws elbv2 describe-listeners --load-balancer-arn <labs-alb-arn>` |
| Subnet IDs | Same subnets scout uses (in `LABS_SUBNET` GitHub secret) |
| Security group ID | Same SG scout uses (in `LABS_SECURITY_GROUP` GitHub secret) |

After setup, create the `ace_web` database on the shared RDS instance:

```bash
psql "postgresql://<admin>:<pass>@<host>:5432/postgres" -c "CREATE DATABASE ace_web;"
```

### Google Drive service account secret

The opportunity Workbench reads Google Drive via a shared service
account. The SA JSON key is stored in AWS Secrets Manager as a
SecretString and delivered to ECS as env var `ACE_DRIVE_SA_KEY_JSON`.

**One-time setup:**

1. Download the SA key JSON from the GCP console for the
   `ace-<project>@<project>.iam.gserviceaccount.com` service account
   (the same SA used by the `ace` CLI plugin).
2. Create the secret:
   ```bash
   aws secretsmanager create-secret \
     --name labs-jj-ace-web-drive-sa-key-json \
     --description "Google service account key JSON for the ACE Drive access" \
     --secret-string file:///path/to/sa-key.json \
     --region us-east-1
   ```
3. Update `deploy/aws/ace-web.cfn.yaml` — the `ValueFrom` ARN for
   `ACE_DRIVE_SA_KEY_JSON` needs the 6-character suffix that Secrets
   Manager generates on create (e.g.
   `...-drive-sa-key-json-AbCdEf`). Grab it with:
   ```bash
   aws secretsmanager describe-secret \
     --secret-id labs-jj-ace-web-drive-sa-key-json \
     --query ARN --output text
   ```
4. Confirm the task execution role's resource policy covers the new
   secret ARN. The existing policy uses a `labs-jj-ace-web-*` wildcard
   which should match.
5. Delete the downloaded JSON file from local disk.

**Rotation:** see `docs/learnings/drive-service-account.md`.

### ALB target-group stickiness

**Owned by CloudFormation** — the target group's `stickiness.*` attributes
are declared in `deploy/aws/ace-web.cfn.yaml` (moved there from a workflow
step in PR #696), so every deploy re-applies them and any manual change is
healed. You should not need to set this by hand.

Nothing in ace-web depends on it for runs any more: they execute on canopy,
and the in-container `claude -p` runner it once served was removed.

To inspect the live values:

```bash
aws elbv2 describe-target-group-attributes \
  --region us-east-1 \
  --target-group-arn $(aws elbv2 describe-target-groups \
    --region us-east-1 --names labs-jj-ace-web-tg \
    --query 'TargetGroups[0].TargetGroupArn' --output text)
```

Chat traffic is multi-task safe (Redis channel layer), so if the
pinned task dies the user's next request fails over cleanly to a new
task. The new task pays one cold spawn for that user's first chat
turn, then reuses for the rest of the 1-hour window.

**Failover caveat for Phase 1B**: the long-lived subprocess pool is
in-memory per task, so a task replacement (deploy, OOM, hard kill)
loses all live sessions on that task. Each affected user pays a
cold-spawn on their next turn. The Phase 1B plan flagged this and
deferred a cross-task pool (durable state + RPC fan-out) as out of
scope; the 1-hour stickiness window keeps the pain bounded for normal
operations.

## Deploy workflow

Triggered manually from GitHub Actions:

1. Go to **Actions → "Deploy to Labs (AWS)" → "Run workflow"**
2. Select options:
   - `deploy_target`: `auto` (let change detection decide), `all`,
     `backend-only`, or `frontend-only`
   - `run_migrations`: `true` on the first deploy and any schema-changing
     deploy; `false` otherwise
3. The workflow:
   - Authenticates via OIDC using `AWS_ROLE_ARN`
   - Builds and pushes backend + frontend images to ECR in parallel
   - Runs `manage.py migrate --noinput` as a one-off FARGATE task (if
     `run_migrations=true`)
   - Runs `aws cloudformation deploy` with `ImageTag=<sha>`; CloudFormation
     registers the task definition and rolls the service atomically, with a
     deployment circuit breaker
   - POSTs `/api/w/<ws>/sessions/resume-interrupted` to relaunch ACE opp runs
     the rollout killed

## Local development

```bash
docker compose up
```

Backend at `http://localhost:8000`. No path prefix locally — `FORCE_SCRIPT_NAME`
is only set in `config/settings/connectlabs.py`, not in `development.py`.
The Vite dev server runs separately:

```bash
cd frontend && npm run dev
```

For prod-parity testing with the full two-container layout (backend + nginx
sidecar):

```bash
docker compose --profile prod-parity up
```

Then visit `http://localhost:3000/ace/`. This builds and runs the nginx
container with the real Vite bundle and exercises the same routing as
production.

## E2E tests

Phase 3's multi-player WebSocket flow has a Playwright smoke test at
`e2e/tests/multiplayer.spec.ts`. It uses a dev-only hook gated by
`ACE_ALLOW_TEST_LOGIN` (True only in `config/settings/development.py` +
`config/settings/e2e.py`): `POST /auth/test-login/` creates or logs in a
`@dimagi.com` user without going through OAuth.

The suite runs the whole stack (Django + Channels + React) against a
file-backed sqlite, `InMemoryChannelLayer`, and fakeredis via
`config/asgi_e2e.py` — no Docker, Postgres, or Redis required. See
`e2e/README.md` for run instructions.

These hooks are **impossible to enable in production** — the URL
registration itself requires both `ACE_ALLOW_TEST_LOGIN` and `DEBUG`
to be True, and `production.py` / `connectlabs.py` both inherit
`DEBUG=False` from base.

## Phase 3 Redis setup (`REDIS_URL`)

Phase 3 introduces `channels-redis` and WebSocket presence storage, both
of which require a Redis endpoint shared across ECS tasks. The connection
string is exposed to the `api` container as the `REDIS_URL` env var,
sourced from AWS Secrets Manager alongside `DATABASE_URL`.

**What uses it:**
- `config/settings/base.py` — `CHANNEL_LAYERS` points `RedisChannelLayer`
  at `REDIS_URL` for cross-task WebSocket broadcast
- `apps/common/redis_client.py` — `get_redis()` reads `settings.ACE_REDIS_URL`
  for presence HASH read/write (`apps/sessions/presence.py`) and draft
  state machine bookkeeping

**Value shape:** `redis://<elasticache-primary-endpoint>:6379/2` — the
shared labs ElastiCache cluster (`labs-jj-redis`), DB index 2. The Django
cache takes the next index, /3 (`config/settings/base.py`). The other
indexes belong to other tenants: connect-labs uses /0 (Celery + its
cache) and canopy-web /1. A new tenant takes the next free pair.

**Create the secret** (first time only):

```bash
aws secretsmanager create-secret \
  --region us-east-1 \
  --name labs-jj-ace-web-redis-url \
  --secret-string "redis://<elasticache-primary-endpoint>:6379/2"
```

Then update `deploy/aws/ace-web.cfn.yaml` — the `REDIS_URL` entry in
the `secrets` array uses a placeholder ARN without the AWS-appended random
suffix. Replace it with the real ARN from `aws secretsmanager describe-secret
--secret-id labs-jj-ace-web-redis-url --query ARN`.

**Verify it's set in a running task:**

```bash
aws ecs execute-command \
  --region us-east-1 \
  --cluster labs-jj-cluster \
  --task <task-id> \
  --container api \
  --interactive \
  --command "/bin/sh -c 'env | grep REDIS_URL'"
```

**Multiple ECS tasks:** the old `InMemoryChannelLayer` pinned ace-web to a
single task (see `docs/learnings/channels-single-instance.md`). With
channels-redis the service runs `DesiredCount: 2` (`deploy/aws/ace-web.cfn.yaml`);
any new in-process state must be safe across tasks.

## WebSocket proxy path

Two WebSocket routes are live (ace-web's own chat socket,
`ws/sessions/<slug>/`, was retired in PR #687):

- `wss://labs.connect.dimagi.com/ace/ws/opps/<slug>/[runs/<run>/]` —
  opp-workbench live updates (`apps/opps/routing.py`)
- `wss://labs.connect.dimagi.com/ace/ws/presence/` — cross-app viewer
  presence (`apps/presence/routing.py`)

The nginx sidecar has a dedicated `/ace/ws/` location block that:

1. Sets the `Upgrade` and `Connection: upgrade` headers so nginx upgrades
   the HTTP/1.1 connection to a WebSocket
2. Rewrites the request URI by stripping the `/ace` prefix (via the
   trailing slash on `proxy_pass http://127.0.0.1:8000/ws/;`)
3. Raises `proxy_read_timeout` / `proxy_send_timeout` to 3600s so
   long-lived idle presence connections don't drop at the default 60s

This prefix strip is necessary because Django's `FORCE_SCRIPT_NAME=/ace`
only applies to HTTP URL reversing — Channels URL routing (mounted in
`config/asgi.py`) registers `ws/...` without any `/ace` prefix. Without the
nginx block the WS handshake would fall through to the `/ace/` SPA catch-all
and return `index.html` instead of upgrading. The local dev Vite proxy in
`frontend/vite.config.ts` mirrors this with a matching `/ace/ws` entry +
`rewrite`.

## Observability

- **Logs:** CloudWatch `/ecs/labs-jj-ace-web` — separate streams for `api`
  and `web` containers
- **Metrics:** ECS service metrics in the AWS console
- **Alarms:** none yet (Phase 5 adds SLO alarms)

## Rotating the canopy signing key

`CANOPY_SIGNING_KEY` (secret `ace-web/canopy-signing-key`) signs every visitor assertion and
ID-JAG ace-web sends canopy. The crypto policy moves it from Ed25519 to RSA-4096 (`PS256`); the
algorithm follows the key, so the move is a key swap. canopy reads ace-web's keys from
`/ace/api/canopy/jwks` (its `ace-web` host site has a JWKS URL and no pasted keys), so nothing
changes in canopy. The whole fleet's order is canopy-web `docs/runbooks/jws-signing-keys.md`.

1. **Deploy code that verifies PS256.** ace-web on `dimagi-canopy` 0.42.0 or later, and canopy-web
   too. Nothing changes on the wire yet.
2. **New key in, old public key kept.** Make the key and get the current key's public half:
   ```bash
   .venv/bin/python manage.py canopy_signing_key --out /tmp/ace-canopy.pem   # prints the public PEM + kid
   AWS_PROFILE=labs aws secretsmanager get-secret-value --secret-id ace-web/canopy-signing-key \
       --query SecretString --output text | sed 's/\\n/\n/g' | openssl pkey -pubout   # the OLD public PEM
   ```
   Add the old public PEM to the task definition's `Environment` in `deploy/aws/ace-web.cfn.yaml`
   as `CANOPY_RETIRED_PUBLIC_KEYS` (one line, newlines written `\n`; a public key is not a secret)
   and merge that. Then put the new key in the secret:
   ```bash
   AWS_PROFILE=labs aws secretsmanager put-secret-value --secret-id ace-web/canopy-signing-key \
       --secret-string file:///tmp/ace-canopy.pem && rm /tmp/ace-canopy.pem
   ```
3. **Deploy** (the workflow above). Check `https://labs.connect.dimagi.com/ace/api/canopy/jwks`
   lists an `RSA` key with `alg: PS256` first and the old `OKP` key after it, and open one chat.
4. **After the window** (an hour is plenty: canopy caches a site's keys for ten minutes and an
   assertion lives a minute): remove `CANOPY_RETIRED_PUBLIC_KEYS` from the CloudFormation file.
   Once canopy-web's own keys are RSA too (its runbook, step 3), also set
   `CANOPY_ACCEPTED_JWS_ALGORITHMS=PS256` there, so ace-web accepts nothing else from canopy. Not
   before: ace-web would refuse canopy's EdDSA client assertion and every host grant. Deploy.

Undo before step 4: put the old private key back in the secret and deploy; its public half is
still published.

## Rollback

CloudFormation owns the task definition and service, so roll back by
redeploying the previous commit — re-run "Deploy to Labs (AWS)" against it, or
apply the template directly with the older image tag:

```bash
aws cloudformation deploy --stack-name ace-web \
  --template-file deploy/aws/ace-web.cfn.yaml \
  --capabilities CAPABILITY_IAM --parameter-overrides ImageTag=<previous-sha>
```

Do **not** roll back with `aws ecs update-service --task-definition <old-rev>`.
It works for about a minute and then reads as stack drift: the next
`cloudformation deploy` — including an unrelated one by someone else — silently
puts the service back on the template's definition.

If the schema also changed, roll the code back first and only then decide about
the migration; a reverse migration is a separate, deliberate step.

## Cost

Estimated incremental cost: **~$5-15/month** (shared ALB, RDS, ElastiCache,
VPC amortized across all labs tenants — only the ECS task CPU/memory and
ECR storage are ace-web-specific).

## Troubleshooting

**503 from the ALB** — target group has no healthy targets. Check
CloudWatch logs for the `api` container. Usually a `DJANGO_SECRET_KEY` or
`DATABASE_URL` misconfiguration, or a failed migration.

**Health check failing** — the ALB health check hits `/ace/api/health` via
the nginx container on port 3000. Verify nginx is proxying correctly
(reproduce locally with `docker compose --profile prod-parity up`) and
that the Django `/api/health` endpoint is still reachable without auth.

**OAuth callback loop** — verify the Connect OAuth application's
callback URL is exactly `https://labs.connect.dimagi.com/ace/auth/callback/`
and the `CONNECT_OAUTH_CLIENT_ID` / `CONNECT_OAUTH_CLIENT_SECRET` secrets
in AWS Secrets Manager match what's in the Connect admin.

**CSRF failures after login** — verify `SESSION_COOKIE_NAME=sessionid_ace`
and `CSRF_COOKIE_NAME=csrftoken_ace` are active (from
`config/settings/connectlabs.py`). Collisions with scout's cookies on the
shared `labs.connect.dimagi.com` domain cause surprising failures.

**Admin POST returns 403** — `CSRF_TRUSTED_ORIGINS` in `connectlabs.py`
must include `https://labs.connect.dimagi.com`. Without this, any POST
from the ALB-fronted origin is rejected regardless of the CSRF token.

**Migrations not applied** — the `run_migrations` workflow input must be
set to `true`. Migrations run as a one-off FARGATE task BEFORE the
rolling deploy, against the `:latest` image tag (which CI has just pushed).
