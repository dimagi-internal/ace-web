import { render, waitFor } from "@testing-library/react";
import { RouterProvider, createMemoryRouter } from "react-router-dom";
import { afterAll, describe, expect, it, vi } from "vitest";

/**
 * A logged-out visitor opening the app must go straight to sign-in.
 *
 * Every API call answers 401 with the server's real problem+json body. The
 * typed client's auth middleware starts the redirect to /auth/login/, and
 * from then on nothing it touched may render: the page is about to unload,
 * and a component handed an empty result in the meantime (TopNav's
 * WorkspaceSwitcher reads `all.length`) throws into React Router's default
 * error boundary, which the visitor sees flash before sign-in.
 *
 * This renders the real shell — App, TopNav, WorkspaceSwitcher, UserMenu,
 * useWorkspace and the index route's redirect — under a router with no
 * errorElement, as router.tsx mounts it. Only the presence socket is
 * stubbed (jsdom has no server to connect to).
 */

// Installed before any app module loads: the typed client captures
// `globalThis.fetch` when it is created, at import time.
const nav = vi.hoisted(() => {
  const state = { assignedHref: null as string | null };
  const AUTH_PROBLEM = {
    type: "https://ace-web.dimagi.com/problems/auth",
    title: "Authentication required",
    status: 401,
    detail: "This endpoint requires an authenticated session.",
  };
  // A browser resolves the client's relative URLs against the page; Node's
  // Request refuses them, so resolve them the same way here.
  const NodeRequest = globalThis.Request;
  globalThis.Request = class extends NodeRequest {
    constructor(input: RequestInfo | URL, init?: RequestInit) {
      super(typeof input === "string" ? new URL(input, "http://localhost") : input, init);
    }
  } as typeof Request;
  globalThis.fetch = (async (input: RequestInfo | URL) => {
    const url = input instanceof Request ? input.url : String(input);
    const instance = new URL(url, "http://localhost").pathname;
    return new Response(JSON.stringify({ ...AUTH_PROBLEM, instance }), {
      status: 401,
      headers: { "Content-Type": "application/problem+json" },
    });
  }) as typeof fetch;
  // jsdom cannot navigate; record where the app sends the visitor instead.
  const real = window.location;
  const set = (value: string) => {
    state.assignedHref = value;
  };
  Object.defineProperty(globalThis, "location", {
    configurable: true,
    value: {
      origin: real.origin,
      protocol: real.protocol,
      host: real.host,
      hostname: real.hostname,
      port: real.port,
      pathname: "/ace/",
      search: "",
      hash: "",
      get href() {
        return state.assignedHref ?? `${real.origin}/ace/`;
      },
      set href(value: string) {
        set(value);
      },
      assign: set,
      replace: set,
      reload: () => {},
    },
  });
  return { state, real };
});

vi.mock("canopy-ui/presence", async (importOriginal) => {
  const actual = await importOriginal<typeof import("canopy-ui/presence")>();
  return { ...actual, usePresence: () => ({ viewers: [] }) };
});

import { App } from "../App";
import { NoWorkspaceRedirect } from "../pages/NoWorkspaceRedirect";

afterAll(() => {
  Object.defineProperty(globalThis, "location", { configurable: true, value: nav.real });
});

describe("logged-out visitor", () => {
  it("is sent to sign-in without hitting an error boundary", async () => {
    const errors = vi.spyOn(console, "error").mockImplementation(() => {});
    const router = createMemoryRouter(
      [
        {
          path: "/",
          element: <App />,
          children: [{ index: true, element: <NoWorkspaceRedirect subPath="opps" /> }],
        },
      ],
      { initialEntries: ["/"] },
    );

    const { container } = render(<RouterProvider router={router} />);

    await waitFor(() => expect(nav.state.assignedHref ?? "").toContain("/auth/login/?next="));
    // Let every pending 401 settle and React flush whatever it would render.
    await new Promise((resolve) => setTimeout(resolve, 50));

    expect(container.textContent).not.toMatch(/Unexpected Application Error/);
    const logged = errors.mock.calls.map((args) => args.map(String).join(" ")).join("\n");
    expect(logged).not.toMatch(/ErrorBoundary|caught the following error|Cannot read properties of undefined/);
    errors.mockRestore();
  });
});
