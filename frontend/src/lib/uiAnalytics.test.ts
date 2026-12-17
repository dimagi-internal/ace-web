import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { createMemoryRouter, matchRoutes } from "react-router-dom";

import { router } from "../router";
import {
  SETTLE_MS,
  configureUiAnalytics,
  flushPageview,
  isRedirectRoute,
  loadUiAnalytics,
  resetUiAnalyticsForTests,
  routeTemplate,
  safeReferrer,
  templateFromPattern,
  trackEvent,
  trackNavigation,
  trackRouter,
} from "./uiAnalytics";

const CONFIG = { host_url: "https://labs.example.org/umami/", website_id: "site-1" };

/** The JSON bodies POSTed to Umami, in order. */
function sent(fetchMock: ReturnType<typeof vi.fn>) {
  return fetchMock.mock.calls
    .filter(([url]) => String(url).endsWith("/api/send"))
    .map(([, init]) => JSON.parse((init as RequestInit).body as string).payload);
}

/** The template ace-web's REAL route table gives a path. */
function templateFor(path: string) {
  const matches = matchRoutes(router.routes, path) ?? [];
  return { template: routeTemplate(matches), redirect: isRedirectRoute(matches) };
}

describe("URL templating", () => {
  it("turns every id in ace-web's real routes into a placeholder", () => {
    expect(templateFor("/w/acme-ws/opps/malaria-nets/runs/2026-12-01-abc").template).toBe(
      "/w/{workspaceSlug}/opps/{slug}/runs/{runId}",
    );
    expect(templateFor("/w/acme-ws/opps/malaria-nets/runs/r1/steps/idea-to-pdd").template).toBe(
      "/w/{workspaceSlug}/opps/{slug}/runs/{runId}/steps/{skill}",
    );
    expect(templateFor("/w/acme-ws/opps/compare/a/b").template).toBe(
      "/w/{workspaceSlug}/opps/compare/{slugA}/{slugB}",
    );
    expect(templateFor("/opps/acme-ws/malaria/runs/r9/summary").template).toBe(
      "/opps/{workspace}/{slug}/runs/{runId}/summary",
    );
    expect(templateFor("/sims/secret-share-token").template).toBe("/sims/{token}");
    expect(templateFor("/invite/invite-token").template).toBe("/invite/{token}");
    expect(templateFor("/w/acme-ws/chat/c/9f1e").template).toBe("/w/{workspaceSlug}/chat/c/{canopyId}");
    expect(templateFor("/settings").template).toBe("/settings");
  });

  it("never lets a path segment from the URL through", () => {
    const secret = "zz-private-slug-123";
    for (const path of [
      `/w/${secret}/opps`,
      `/w/${secret}/opps/${secret}`,
      `/w/${secret}/videos/${secret}/runs/${secret}`,
      `/opps/${secret}/${secret}/runs/${secret}/summary`,
      `/sims/${secret}`,
    ]) {
      expect(templateFor(path).template).not.toContain(secret);
    }
  });

  it("marks the redirect stubs, and only them", () => {
    expect(templateFor("/").redirect).toBe(true);
    expect(templateFor("/opps").redirect).toBe(true);
    expect(templateFor("/w/acme/").redirect).toBe(true);
    expect(templateFor("/w/acme/chat").redirect).toBe(true);
    expect(templateFor("/w/acme/chat/old-slug").redirect).toBe(true);
    expect(templateFor("/w/acme/simulations/s1").redirect).toBe(true);
    expect(templateFor("/w/acme/opps").redirect).toBe(false);
    expect(templateFor("/w/acme/chat/old-slug/structure").redirect).toBe(false);
    expect(templateFor("/opps/some-slug").redirect).toBe(false);
  });

  it("handles optional segments, splats and no match", () => {
    expect(templateFromPattern("/a/:id?/b", {})).toBe("/a/b");
    expect(templateFromPattern("/a/:id?/b", { id: "x" })).toBe("/a/{id}/b");
    expect(templateFromPattern("/files/*", { "*": "x/y" })).toBe("/files/{path}");
    expect(routeTemplate([])).toBe("/{unmatched}");
  });

  it("keeps only the origin of another site's referrer, and drops ace-web's own", () => {
    const own = "https://labs.example.org";
    expect(safeReferrer("https://mail.google.com/mail/u/0/#inbox/abc?x=1", own)).toBe(
      "https://mail.google.com/",
    );
    expect(safeReferrer("https://labs.example.org/ace/w/acme/opps", own)).toBe("");
    expect(safeReferrer("javascript:alert(1)", own)).toBe("");
    expect(safeReferrer("", own)).toBe("");
  });
});

describe("beacons", () => {
  let fetchMock: ReturnType<typeof vi.fn>;

  beforeEach(() => {
    resetUiAnalyticsForTests();
    vi.useFakeTimers();
    fetchMock = vi.fn(() => Promise.resolve(new Response("{}")));
    vi.stubGlobal("fetch", fetchMock);
  });
  afterEach(() => {
    vi.useRealTimers();
    vi.unstubAllGlobals();
  });

  it("sends a settled view with a template, the user id, no cookies and nothing else", () => {
    configureUiAnalytics(CONFIG, 42);
    trackNavigation("/w/{workspaceSlug}/opps", "/w/acme/opps");
    expect(sent(fetchMock)).toHaveLength(0);
    vi.advanceTimersByTime(SETTLE_MS);
    const [payload] = sent(fetchMock);
    expect(payload).toMatchObject({ website: "site-1", url: "/w/{workspaceSlug}/opps", id: "42" });
    expect(Object.keys(payload).sort()).toEqual(["hostname", "id", "language", "screen", "url", "website"]);
    const [url, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect(url).toBe("https://labs.example.org/umami/api/send");
    expect(init.credentials).toBe("omit");
    // Same origin as ace-web: the default policy would put the full page URL in `Referer`.
    expect(init.referrerPolicy).toBe("no-referrer");
    expect(new Headers(init.headers).has("Authorization")).toBe(false);
  });

  it("counts a client-side redirect hop as NO page view — only the route it settles on", () => {
    configureUiAnalytics(CONFIG, 1);
    // `/` (a redirect stub) → `/w/acme/opps` (index redirect inside the workspace) → the list.
    trackNavigation("/", "/", true);
    trackNavigation("/w/{workspaceSlug}", "/w/acme", true);
    trackNavigation("/w/{workspaceSlug}/opps", "/w/acme/opps");
    vi.advanceTimersByTime(SETTLE_MS);
    expect(sent(fetchMock).map((p) => p.url)).toEqual(["/w/{workspaceSlug}/opps"]);
  });

  it("drops a real route left before it settled (an in-page redirect), keeping the first referrer", () => {
    configureUiAnalytics(CONFIG, 1);
    trackNavigation("/w/{workspaceSlug}/opps", "/w/acme/opps");
    vi.advanceTimersByTime(SETTLE_MS);
    trackNavigation("/w/{workspaceSlug}/opps/{slug}", "/w/acme/opps/x");
    vi.advanceTimersByTime(200);
    trackNavigation("/w/{workspaceSlug}/opps/{slug}/runs/{runId}", "/w/acme/opps/x/runs/r1");
    vi.advanceTimersByTime(SETTLE_MS);
    const views = sent(fetchMock);
    expect(views.map((p) => p.url)).toEqual([
      "/w/{workspaceSlug}/opps",
      "/w/{workspaceSlug}/opps/{slug}/runs/{runId}",
    ]);
    expect(views[1].referrer).toBe("/w/{workspaceSlug}/opps");
  });

  it("does not count a query-only change, and sends a held view when the page hides", () => {
    configureUiAnalytics(CONFIG, 1);
    trackNavigation("/w/{workspaceSlug}/opps", "/w/acme/opps");
    trackNavigation("/w/{workspaceSlug}/opps", "/w/acme/opps"); // ?view= changed
    flushPageview(); // pagehide
    vi.advanceTimersByTime(SETTLE_MS);
    expect(sent(fetchMock)).toHaveLength(1);
  });

  it("drives page views from a real data router, redirect included", async () => {
    configureUiAnalytics(CONFIG, 1);
    const memory = createMemoryRouter(
      [
        { path: "/", handle: { analytics: "redirect" }, element: null },
        { path: "/w/:workspaceSlug/opps", element: null },
      ],
      { initialEntries: ["/"] },
    );
    trackRouter(memory);
    await memory.navigate("/w/acme/opps", { replace: true });
    vi.advanceTimersByTime(SETTLE_MS);
    expect(sent(fetchMock).map((p) => p.url)).toEqual(["/w/{workspaceSlug}/opps"]);
  });

  it("events carry the page template and the given names only", () => {
    configureUiAnalytics(CONFIG, 1);
    trackNavigation("/w/{workspaceSlug}/opps/{slug}", "/w/acme/opps/x");
    vi.advanceTimersByTime(SETTLE_MS);
    trackEvent("view-switch", { view: "runs" });
    const event = sent(fetchMock)[1];
    expect(event).toMatchObject({ url: "/w/{workspaceSlug}/opps/{slug}", name: "view-switch", data: { view: "runs" } });
  });

  it("is silent when off or signed out, dropping what it queued", () => {
    trackNavigation("/w/{workspaceSlug}/opps", "/w/acme/opps");
    vi.advanceTimersByTime(SETTLE_MS);
    configureUiAnalytics(null, null);
    trackEvent("view-switch", { view: "runs" });
    expect(sent(fetchMock)).toHaveLength(0);
  });

  it("sends what queued before the config arrived", () => {
    trackNavigation("/w/{workspaceSlug}/opps", "/w/acme/opps");
    vi.advanceTimersByTime(SETTLE_MS);
    configureUiAnalytics(CONFIG, 7);
    expect(sent(fetchMock).map((p) => p.id)).toEqual(["7"]);
  });

  it("loads the config from /api/auth/me, and a 401 (signed out) means off", async () => {
    fetchMock.mockImplementation(() => Promise.resolve(new Response("{}", { status: 401 })));
    trackNavigation("/sims/{token}", "/sims/t");
    vi.advanceTimersByTime(SETTLE_MS);
    await loadUiAnalytics("/ace/");
    expect(fetchMock.mock.calls[0][0]).toBe("/ace/api/auth/me");
    expect(sent(fetchMock)).toHaveLength(0);

    resetUiAnalyticsForTests();
    fetchMock.mockReset();
    fetchMock.mockImplementation((url: string) =>
      Promise.resolve(
        new Response(String(url).endsWith("/api/auth/me") ? JSON.stringify({ id: 5, ui_analytics: CONFIG }) : "{}"),
      ),
    );
    trackNavigation("/settings", "/settings");
    vi.advanceTimersByTime(SETTLE_MS);
    await loadUiAnalytics("/ace/");
    expect(sent(fetchMock).map((p) => [p.url, p.id])).toEqual([["/settings", "5"]]);
  });
});
