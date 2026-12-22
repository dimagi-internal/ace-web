# UI analytics (Umami)

ace-web counts which pages and features people use. The counts go to **ace-web's own website** on
the self-hosted Umami that labs runs (`https://labs.connect.dimagi.com/umami`). No session replay,
no recorder, no heatmaps. The tracking code is ace-web's own (`frontend/src/lib/uiAnalytics.ts`):
no Umami script runs on ace-web's pages, and no code is shared with other products' trackers.

## What is sent

Each beacon is one `POST <UMAMI_HOST_URL>/api/send` with `credentials: "omit"` and
`referrerPolicy: "no-referrer"`, so it carries no cookies, no `Authorization` header and no
`Referer` (the analytics host shares ace-web's origin, so the default policy would send the full
page URL). It holds only:

| field | value |
|---|---|
| `website` | `UMAMI_WEBSITE_ID` |
| `url` | the **route template** of the page, e.g. `/w/{workspaceSlug}/opps/{slug}/runs/{runId}` |
| `referrer` | the previous page's route template. For the first page of a visit coming from another site, that site's **origin only** (`https://mail.google.com/`). Otherwise nothing. |
| `id` | the person's ace-web user id (an opaque number), from `/api/auth/me` |
| `hostname`, `language`, `screen` | what any web analytics sees |
| `name`, `data` | events only: a feature name and fixed names/ids (below) |

Events today:

| event | data | when |
|---|---|---|
| `view-switch` | `{view}`: the tab's fixed name (`phase`, `runs`, `hierarchy`, …) | a person switches a Workbench view tab (tabs live in `?view=`, which page views never carry) |

A new event carries feature names and ids only, never content.

## What is never sent

- **Real paths.** ace-web URLs carry workspace slugs, opp slugs, run ids, simulation ids, share
  and invite tokens. A page is reported only as its route template (`frontend/src/router.tsx`'s
  pattern, `:param` → `{param}`).
- **Query strings, hashes, page titles.**
- **An ace-web URL as a referrer.** It would carry ids; the previous template is sent instead.
- **Email, name, or any other profile field.**
- **Anything from a signed-out visitor.** The public run summary and simulation share links
  load the SPA, but `/api/auth/me` answers 401 and the tracker turns itself off.
- **Content**: decision text, chat messages, run outputs, file names.

## Which page views count

Only the route where a navigation **settles** counts:

- A **redirect stub** (`handle: REDIRECT` in `router.tsx`: `/`, `/opps`, `/w/:ws` index,
  `/w/:ws/chat`, the legacy chat and simulation addresses, …) is never a page view. It passes
  its referrer to the page it lands on. **Mark every new redirect route with the handle.**
- A route that is left within `SETTLE_MS` (1 s) is a redirect hop and is not counted either.
  The view is held, and the next navigation replaces it. A held view is sent when the page is
  hidden or closed.
- A query-only change (a tab in `?view=`, a filter) is not a new page view.

Trade-off: someone who clicks through two pages in under a second counts once, on the page they
stopped at.

## Configuration, and how to turn it off

Two environment variables on the `api` container (`deploy/aws/ace-web.cfn.yaml`). Neither is a
secret:

- `UMAMI_HOST_URL`: the Umami base URL, e.g. `https://labs.connect.dimagi.com/umami`
- `UMAMI_WEBSITE_ID`: the id of the Umami website named `ace-web`

`/api/auth/me` returns them as `ui_analytics` (`apps/auth/api.py::ui_analytics`). **Either one
empty = off**: `ui_analytics` is `null` and the browser sends nothing. To turn it off, set
`UMAMI_WEBSITE_ID` to `""` in the CFN template and deploy. Local dev and tests have both unset.

ace-web sends no Content-Security-Policy header. If one is added, `connect-src` must allow
the Umami origin. Today that is ace-web's own origin (labs), so `'self'` covers it.

## Tests

`frontend/src/lib/uiAnalytics.test.ts` covers templating against the real route table (no URL
segment gets through), redirect stubs, the redirect-hop case, the payload shape (no cookies, no
auth header) and the signed-out case. `apps/auth/tests/test_ui_analytics.py` covers the
`/api/auth/me` config.

# Product areas and weekly area usage (server side)

Umami above counts page views in the browser. It sees no API or MCP calls, no errors and no
latency, and ace-web cannot read it back. The server side fills that gap, per **product area**.

## The manifest

`.canopy/product-areas.yaml` divides ace-web into the areas a user would recognise (Opp
Workbench, Run launch and sessions, Videos, …). Each area lists the `code` that implements it,
its `docs`, the URL `routes` it serves, its `mcp_tools`, and the audit-trail `events` that record
its actions. It is the one source of truth: the recorder and the report both map through it
(`apps/analytics/manifest.py`). A route is a path prefix after the `/ace` script prefix; `*` is
one path segment (a slug or id); the most specific prefix wins.

`apps/analytics/tests/test_product_areas_manifest.py` keeps it honest: every `code` glob matches a
file, every route is served (by a Ninja path, the SPA router or a Django URL), every event is an
audit source the report counts, every MCP tool exists, and every API path, MCP tool and SPA page
is claimed by some area. **A new route or page fails CI until an area claims it.** Area keys are
stable: never rename or reuse one.

## The request recorder

`apps/analytics/middleware.py::AreaUsageMiddleware` writes one `AreaRequest` row per HTTP request
(`analytics_area_requests`): the area (or, for a path no area claims, a prefix of at most two
segments in which any word ace-web does not itself serve becomes `*`), whether it was a
state-changing method, the status, the server time, an exception class name or `HTTP<status>`
for an error, the user's id, an opaque visit key (HMAC of the session key or bearer token), and
the **actor**: `agent` for a bearer token, an MCP call (delegated ones included) or a cookie traded
for a token; `person` for a signed-in browser session; `unclear` when nobody is signed in. Blank
means the row predates the field. An agent driving a person's own signed-in browser looks like the
person.
Never the path, query string, IP, user agent or any content. Health checks, static files, bots
and the report itself are not recorded. A recording failure never fails the request. MCP tool
calls run in-process through Django, so they are recorded under the area of the route they call.

Rows are pruned after `ANALYTICS_RETENTION_DAYS` (default 120). Off switch:
`ANALYTICS_RECORD_REQUESTS=false` (tests default to off).

## The report: `GET /api/analytics/area-usage?week=YYYY-MM-DD`

Also the MCP tool `apps_analytics_api_get_area_usage`. Dimagi staff only (`is_internal`: staff,
or an allowlisted email domain), by session or personal token, like the System overview.
`week` is any day of the week (it starts on that Monday, UTC); the default is the last complete
week. Per area: `requests`, `actions` (successful state-changing requests), `people` (distinct
signed-in users), `sessions` (distinct visit keys), `errors`, `error_classes`, `p95_ms`; plus
`unmapped` (requests no area claims, by prefix) so the manifest can be fixed.

`by_actor` splits `requests`, `actions`, `people`, `sessions` and `errors` into `person` and
`agent`. `unclear` requests are in the totals and in neither part; one account seen on both sides
counts in both. A week with any row that predates the field is not split.

`definitions` says what each metric counts, with a version (`apps/analytics/usage.py::DEFINITIONS`).
**Raise a metric's version when its counting changes**: canopy does not compare weeks across
versions. `complete` is false for a week not over, the week a record began in, and a pruned one.

For a week that ended before the recorder started (`REQUEST_LOG_STARTED`), the report counts from
the audit trail ace-web already keeps (membership, tenancy, second-factor, token, run, upload, archive and share
records, mapped by each area's `events`) and reports only `actions` and `people` for the areas
that have such records; every other metric is omitted, never zeroed. `views` (page views) is
always omitted: they are in Umami, which ace-web does not read.

Counts only: no user ids, emails, names, IPs, workspace or opp slugs, paths or messages
(`apps/analytics/schemas.py` forbids extra fields; `apps/analytics/tests/test_area_usage.py`
drives identifiers through the recorder and checks none reaches the report).

## Reporting to canopy

ace-web sends canopy its own numbers, as itself, through canopy's product API
(`apps/analytics/canopy_report.py`, on the SDK's `canopy_sdk.products`). `manage.py
report_area_usage` sends the manifest (canopy applies the difference at once, except
what a person changed there), then each week's counts as the endpoint above reports them, with the unmapped total
but not its prefixes. The manifest goes first because canopy
keeps numbers only for areas it holds. Every send can be repeated: the same manifest is a no-op,
and a week posted again replaces ALL of what canopy held for it. So every area is always sent, and
a week ace-web can no longer count in full (its request-log rows are pruned or missing, or the
count fails) is skipped, and logged, rather than sent over better numbers.

- **When:** `.github/workflows/report-area-usage-labs.yml`, Mondays 03:17 UTC, as a one-off ECS
  task on the live task definition. It sends the last two complete weeks, so the next run makes
  good a failed one. A failed send fails the workflow, never the app.
- **On demand:** dispatch that workflow with `weeks`, or run `report_area_usage --week YYYY-MM-DD`
  (any day of the week) or `--weeks N`. An audit-trail week with no records is skipped, not sent as zeros; an empty
  request-log week fails the run.
- **Config:** none of its own. Each request is signed with `CANOPY_SIGNING_KEY`, the key ace-web
  already signs with as a canopy host site, and sent to `CANOPY_BASE_URL`; in canopy the product
  is linked to that site. Without those settings (local development) it logs that and sends
  nothing.
- **Error classes:** canopy refuses a whole report over one name that does not look like a class
  name, so `Http404` is sent as `HTTP404` and any other misfit as `OtherError`.
- **Logs:** an error code and HTTP status, or an exception class; never a token, a header or a
  response body.

## Reporting errors to canopy

In production ace-web also tells canopy which errors it has (`apps/analytics/error_reports.py`,
on the SDK's `canopy_sdk.errors`). Everything logged at ERROR or above and every unhandled
exception counts, in requests and background work alike, including errors the code catches and
logs. A background thread sends a summary every few minutes, or within seconds for a kind this
process has not seen.

- **What is sent:** the exception's class, where in the code it happened (file, function, line,
  for each step of the latest one), how often, when, the release (`APP_RELEASE`, the commit), the
  product area and a request id ace-web made. Never the message, the path, the request or a user.
- **It cannot hurt the app:** counting is in memory, sending is on its own thread, and a failed
  send is only tried again later. A canopy that does not take error reports yet is asked hourly.
- **Test it:** `manage.py canopy_test_error` sends one test error and says whether canopy took it.
- **Off switch:** `CANOPY_REPORT_ERRORS=false`. It is off outside production.
