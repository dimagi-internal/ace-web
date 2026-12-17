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
