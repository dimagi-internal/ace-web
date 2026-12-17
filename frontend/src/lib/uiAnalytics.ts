/**
 * UI analytics: page views and a few feature events, sent to ace-web's OWN website on the
 * self-hosted Umami. What is sent, what never is, and how to turn it off:
 * docs/architecture/analytics.md.
 *
 * What leaves the browser is decided here and nowhere else:
 *   - a page is its ROUTE TEMPLATE (`/w/{workspaceSlug}/opps/{slug}/runs/{runId}`), never
 *     the path — ace-web paths carry workspace slugs, opp slugs, run ids, tokens;
 *   - no query string, no hash, no page title;
 *   - a referrer from another site keeps only its origin; one from ace-web is the previous
 *     page's template, or nothing;
 *   - the person is their ace-web user id (`/api/auth/me`'s `id`), never an email or name;
 *   - an event carries feature names and ids, never content.
 *
 * Only the page a navigation SETTLES on is a page view. A redirect stub (a route whose
 * `handle` says `{ analytics: "redirect" }`) is never one, and any route that is left within
 * `SETTLE_MS` (a client-side redirect hop) is not counted either: the view is held, and the
 * next navigation replaces it, keeping its referrer.
 *
 * No Umami script runs on ace-web's pages: this module POSTs the beacon itself, without
 * cookies, so the analytics host gets nothing but the payload below. No session replay.
 *
 * Off is silent: until `configureUiAnalytics` is called with a config, beacons queue (a few,
 * for the first page view); with none — analytics off, or a signed-out visitor — the queue is
 * dropped and every call is a no-op.
 */

export interface UiAnalyticsConfig {
  host_url: string;
  website_id: string;
}

export type EventData = Record<string, string | number | boolean>;

interface Beacon {
  url: string;
  referrer: string;
  name?: string;
  data?: EventData;
}

interface Target {
  send: string;
  website: string;
  userId: string;
}

/** A route left sooner than this after it was reached is a redirect hop, not a page view. */
export const SETTLE_MS = 1000;
/** Beacons held until the config is known (the first page view lands before `/api/auth/me` answers). */
const QUEUE_LIMIT = 20;

let target: Target | null = null;
let off = false;
let queue: Beacon[] = [];
/** The template of the last page view SENT: the next one's referrer, and every event's url. */
let currentTemplate = "";
/** The pathname the router is on (decides whether a state change is a new page). */
let lastPathname: string | null = null;
/** A page view waiting for its navigation to settle. `template: null` = a redirect stub. */
let pending: { template: string | null; referrer: string } | null = null;
let timer: ReturnType<typeof setTimeout> | null = null;

/** Turn analytics on for this browser (a config and a user id) or off for good (null). */
export function configureUiAnalytics(
  config: UiAnalyticsConfig | null | undefined,
  userId: number | null | undefined,
): void {
  if (!config || !config.host_url || !config.website_id || userId == null) {
    off = true;
    target = null;
    queue = [];
    return;
  }
  off = false;
  target = {
    send: `${config.host_url.replace(/\/+$/, "")}/api/send`,
    website: config.website_id,
    userId: String(userId),
  };
  const held = queue;
  queue = [];
  held.forEach(send);
}

/** A route pattern as React Router holds it, made a template: `:param` → `{param}`. An optional
 *  segment the URL did not fill is dropped; a splat is `{path}`. Static segments stay as they are. */
export function templateFromPattern(
  pattern: string,
  params: Record<string, string | undefined> = {},
): string {
  const out: string[] = [];
  for (const segment of pattern.split("/")) {
    if (segment === "") continue;
    if (segment === "*") {
      if (params["*"]) out.push("{path}");
      continue;
    }
    if (segment.startsWith(":")) {
      const optional = segment.endsWith("?");
      const name = segment.slice(1, optional ? -1 : undefined);
      if (optional && !params[name]) continue;
      out.push(`{${name}}`);
      continue;
    }
    out.push(segment.replace(/\?$/, ""));
  }
  return "/" + out.join("/");
}

export interface RouteMatchLike {
  route: { path?: string; handle?: unknown };
  params: Record<string, string | undefined>;
}

/** The template of the page the router matched: its route paths joined (a child's path is
 *  relative to its parent's unless it starts with `/`), then templated. No match → `/{unmatched}`. */
export function routeTemplate(matches: readonly RouteMatchLike[]): string {
  let pattern: string | null = null;
  let params: Record<string, string | undefined> = {};
  for (const match of matches) {
    const path = match.route.path;
    params = match.params;
    if (path == null || path === "") continue;
    pattern =
      path.startsWith("/") || pattern == null ? path : `${pattern.replace(/\/$/, "")}/${path}`;
  }
  if (pattern == null) return "/{unmatched}";
  return templateFromPattern(pattern, params);
}

/** True when the matched page is a redirect stub (`handle: { analytics: "redirect" }`). */
export function isRedirectRoute(matches: readonly RouteMatchLike[]): boolean {
  const last = matches[matches.length - 1];
  const handle = last?.route.handle as { analytics?: string } | undefined;
  return handle?.analytics === "redirect";
}

/** A referrer, made safe: another site's is its origin only; ace-web's own is never sent as a
 *  path (it would carry ids), only as the previous page's template, which the caller passes. */
export function safeReferrer(referrer: string, ownOrigin: string): string {
  if (!referrer) return "";
  let parsed: URL;
  try {
    parsed = new URL(referrer);
  } catch {
    return "";
  }
  if (parsed.origin === ownOrigin) return "";
  if (parsed.protocol !== "https:" && parsed.protocol !== "http:") return "";
  return `${parsed.origin}/`;
}

function send(beacon: Beacon): void {
  if (off) return;
  if (!target) {
    if (queue.length < QUEUE_LIMIT) queue.push(beacon);
    return;
  }
  const payload: Record<string, unknown> = {
    website: target.website,
    hostname: window.location.hostname,
    language: navigator.language,
    screen: `${window.screen.width}x${window.screen.height}`,
    url: beacon.url,
    id: target.userId,
  };
  if (beacon.referrer) payload.referrer = beacon.referrer;
  if (beacon.name) payload.name = beacon.name;
  if (beacon.data) payload.data = beacon.data;
  try {
    void fetch(target.send, {
      method: "POST",
      mode: "cors",
      // Umami shares the labs origin: without this the browser would send ace-web's cookies.
      credentials: "omit",
      // ...and without this, the full page URL (workspace/opp slugs, run ids) in `Referer`.
      referrerPolicy: "no-referrer",
      keepalive: true,
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ type: "event", payload }),
    }).catch(() => {});
  } catch {
    // Analytics never breaks a page.
  }
}

function clearTimer(): void {
  if (timer != null) clearTimeout(timer);
  timer = null;
}

/** Send the held page view now (its navigation settled, or the page is going away). */
export function flushPageview(): void {
  clearTimer();
  const held = pending;
  if (!held || held.template == null) return;
  pending = null;
  currentTemplate = held.template;
  send({ url: held.template, referrer: held.referrer });
}

/** One navigation. `pathname` only decides whether this is a new page (a query-only change,
 *  such as a tab written into `?view=`, is not); it is never sent. A redirect stub holds the
 *  referrer for the page it leads to and is never itself a view. */
export function trackNavigation(template: string, pathname: string, redirect = false): void {
  if (pathname === lastPathname) return;
  const first = lastPathname == null;
  lastPathname = pathname;
  const referrer = pending
    ? pending.referrer
    : first
      ? safeReferrer(document.referrer, window.location.origin)
      : currentTemplate;
  clearTimer();
  if (redirect) {
    pending = { template: null, referrer };
    return;
  }
  pending = { template, referrer };
  timer = setTimeout(flushPageview, SETTLE_MS);
}

/** A named event on the current page. `data` is feature names and ids only — never content. */
export function trackEvent(name: string, data: EventData): void {
  const url = pending?.template ?? (currentTemplate || "/{unmatched}");
  send({ url, referrer: "", name, data });
}

interface RouterLike {
  state: { location: { pathname: string }; matches: readonly RouteMatchLike[] };
  subscribe: (
    fn: (state: { location: { pathname: string }; matches: readonly RouteMatchLike[] }) => void,
  ) => unknown;
}

/** Page views for every navigation of a data router (`router.subscribe`). */
export function trackRouter(router: RouterLike): void {
  const view = (state: RouterLike["state"]) =>
    trackNavigation(routeTemplate(state.matches), state.location.pathname, isRedirectRoute(state.matches));
  view(router.state);
  router.subscribe(view);
  if (typeof window !== "undefined") {
    // A page left before it settled is still a page view: send it on the way out.
    window.addEventListener("pagehide", flushPageview);
    document.addEventListener("visibilitychange", () => {
      if (document.visibilityState === "hidden") flushPageview();
    });
  }
}

/** Fetch the config from `/api/auth/me` and turn analytics on or off. A plain fetch, not the API
 *  client: a signed-out visitor (the public run summary) gets a 401 that must NOT bounce them
 *  to sign-in — it just means "not tracked". */
export async function loadUiAnalytics(baseUrl: string): Promise<void> {
  try {
    const res = await fetch(`${baseUrl.replace(/\/+$/, "")}/api/auth/me`, {
      credentials: "same-origin",
      headers: { Accept: "application/json" },
    });
    if (!res.ok) {
      configureUiAnalytics(null, null);
      return;
    }
    const me = (await res.json()) as { id?: number; ui_analytics?: UiAnalyticsConfig | null };
    configureUiAnalytics(me.ui_analytics, me.id);
  } catch {
    configureUiAnalytics(null, null);
  }
}

/** For tests: forget everything. */
export function resetUiAnalyticsForTests(): void {
  clearTimer();
  target = null;
  off = false;
  queue = [];
  currentTemplate = "";
  lastPathname = null;
  pending = null;
}
