import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";

import { v2ToOppCard } from "@/api/opps";
import type { RunSummary } from "@/api/types.ws";
import { OppCardItem } from "@/components/opps/OppCard";
import { RunsTable } from "@/components/opps/RunsTable";
import { OppRunsList } from "@/components/views/hierarchy/OppRunsList";
import OppListPage from "@/pages/OppListPage";
import OppSummaryPage from "@/pages/OppSummaryPage";

// openapi-fetch keeps the fetch and Request it finds at import, so both go in
// before it loads; Node's Request also refuses the relative URLs a browser takes.
const fetchSpy = vi.hoisted(() => {
  const spy = vi.fn<typeof fetch>();
  globalThis.fetch = spy;
  const Native = globalThis.Request;
  globalThis.Request = class extends Native {
    constructor(input: RequestInfo | URL, init?: RequestInit) {
      super(typeof input === "string" ? new URL(input, "http://localhost") : input, init);
    }
  };
  return spy;
});

// "We could not read it" must never look like "there is nothing here", and a
// true empty must still look empty (ace-web#938). Driven through fetch, so the
// status -> code -> words chain is what is under test.

const PROBLEM = {
  type: "https://ace-web.dimagi.com/problems/upstream",
  title: "We couldn't read this from Google Drive",
  status: 503,
  detail: "…",
  extras: { code: "drive_unreadable" },
};

function answer(status: number, body: unknown) {
  return () =>
    Promise.resolve(
      new Response(JSON.stringify(body), {
        status,
        headers: { "Content-Type": "application/problem+json" },
      }),
    );
}

afterEach(() => fetchSpy.mockReset());

function at(path: string, pattern: string, element: React.ReactNode) {
  return render(
    <MemoryRouter initialEntries={[path]}>
      <Routes>
        <Route path={pattern} element={element} />
      </Routes>
    </MemoryRouter>,
  );
}

const run = (over: Partial<RunSummary>): RunSummary => ({
  run_id: "20260102-0900",
  current_phase: null,
  current_step: null,
  mode: null,
  last_actor: null,
  last_actor_at: null,
  ...over,
});

describe("opps list", () => {
  const list = () => at("/w/ws/opps", "/w/:workspaceSlug/opps", <OppListPage />);

  it("says it could not read Drive, and a retry reads again", async () => {
    fetchSpy.mockImplementation(answer(503, PROBLEM));
    list();
    expect(await screen.findByText("We couldn't read this from Google Drive")).toBeInTheDocument();
    expect(screen.getByText(/does not mean anything is missing or deleted/)).toBeInTheDocument();
    expect(screen.queryByText("No opportunities yet")).toBeNull();

    fetchSpy.mockImplementation(answer(200, { items: [], total: 0 }));
    fireEvent.click(screen.getByText("Retry"));
    expect(await screen.findByText("No opportunities yet")).toBeInTheDocument();
  });

  it("keeps an opp it could not read, without claiming it has no runs", () => {
    render(
      <MemoryRouter>
        <OppCardItem
          opp={v2ToOppCard({ slug: "alpha", title: "alpha", status: "error", run_count: 0 })}
          workspaceSlug="ws"
          isExpanded={false}
          tagFilter={[]}
          canCompare={false}
          onToggleExpanded={vi.fn()}
          onToggleTag={vi.fn()}
          onRequestDelete={vi.fn()}
          onRequestCompare={vi.fn()}
        />
      </MemoryRouter>,
    );
    expect(screen.getByText("Couldn't load")).toBeInTheDocument();
    expect(screen.getByText(/couldn't read all of this opportunity/)).toBeInTheDocument();
    expect(screen.queryByText("0 runs")).toBeNull();
  });
});

describe("runs", () => {
  it("stops loading and says the list could not be read", async () => {
    fetchSpy.mockImplementation(answer(503, PROBLEM));
    render(<MemoryRouter><OppRunsList oppSlug="alpha" workspaceSlug="ws" /></MemoryRouter>);
    expect(await screen.findByText("We couldn't read this from Google Drive")).toBeInTheDocument();
    expect(screen.queryByText("Loading runs…")).toBeNull();
  });

  it("marks an unreadable run instead of calling it queued", () => {
    render(
      <MemoryRouter>
        <RunsTable
          runs={[run({ unreadable: true }), run({ run_id: "20260101-0900" })]}
          workspaceSlug="ws"
          oppSlug="alpha"
        />
      </MemoryRouter>,
    );
    expect(screen.getByText("couldn't read")).toBeInTheDocument();
    expect(screen.getAllByText("queued")).toHaveLength(1);
  });
});

describe("partner page", () => {
  const page = () =>
    at("/opps/ws/alpha/runs/r1/summary", "/opps/:workspace/:slug/runs/:runId/summary",
      <OppSummaryPage />);

  it("tells could-not-read, not-found and any other failure apart", async () => {
    fetchSpy.mockImplementation(answer(503, PROBLEM));
    const { unmount } = page();
    expect(await screen.findByText("We couldn't read this from Google Drive")).toBeInTheDocument();
    expect(screen.queryByText("Not found")).toBeNull();
    const calls = fetchSpy.mock.calls.length;
    fireEvent.click(screen.getByText("Try again"));
    await waitFor(() => expect(fetchSpy.mock.calls.length).toBeGreaterThan(calls));
    unmount();

    fetchSpy.mockImplementation(answer(404, { title: "Not found", status: 404 }));
    const second = page();
    expect(await screen.findByText("Not found")).toBeInTheDocument();
    second.unmount();

    fetchSpy.mockImplementation(answer(500, { title: "x", status: 500 }));
    page();
    expect(await screen.findByText("This page didn't load")).toBeInTheDocument();
  });
});
