import { fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";

// The run page offers a "Built from" tab only for a run built from the
// content library; the panel is tested on its own (BuiltFromPanel.test.tsx).

const getOpp = vi.fn();
vi.mock("../../api/opps", () => ({ getOpp: (...a: unknown[]) => getOpp(...a) }));
vi.mock("../../api/oppCache", () => ({ dropOpp: vi.fn() }));
vi.mock("../../hooks/useOppSocket", () => ({
  useOppSocket: () => ({ sendDecisionEdit: vi.fn(), sendDecisionRevert: vi.fn() }),
}));
vi.mock("../../components/replay/useReplay", () => ({
  useReplay: () => ({ active: false, start: vi.fn() }),
}));
vi.mock("../../components/views/PhaseView", () => ({ PhaseView: () => null }));
vi.mock("../../components/opps/WorkbenchHeader", () => ({ WorkbenchHeader: () => null }));
vi.mock("../../components/opps/RunsTable", () => ({ RunsTable: () => null }));
vi.mock("../../components/opps/ForkOppDialog", () => ({ ForkOppDialog: () => null }));
vi.mock("@/components/opps/ClonedToBanner", () => ({ ClonedToBanner: () => null }));

vi.mock("../../components/opps/ProgramDesignTab", () => ({
  ProgramDesignTab: (p: { workspaceSlug: string; oppSlug: string }) => (
    <div data-testid="design-tab">{`${p.workspaceSlug}/${p.oppSlug}`}</div>
  ),
}));

const getLibraryBuildCached = vi.fn();
vi.mock("@/api/libraryBuild", async (orig) => ({
  ...(await orig<typeof import("@/api/libraryBuild")>()),
  getLibraryBuildCached: (...a: unknown[]) => getLibraryBuildCached(...a),
}));

vi.mock("@/api/libraryRun", async (orig) => ({
  ...(await orig<typeof import("@/api/libraryRun")>()),
  getLibraryProgram: () => Promise.reject(new Error("not needed here")),
}));

const { default: OppRunPage } = await import("../OppRunPage");

const SNAPSHOT = {
  opp: { slug: "opp", display_name: "Opp" },
  pdd_body: "",
  runs: [{ run_id: "20260926-1413", last_actor_at: null }],
  selected_run_id: "20260926-1413",
  phases: [],
  current_run: {
    run_id: "20260926-1413", mode: "auto", status: "complete", started_at: null,
    completed_at: null, current_phase: null, current_step: null, skill_versions: {},
    notes: "", steps: [], decisions: [],
  },
};

function renderAt(url: string) {
  return render(
    <MemoryRouter initialEntries={[url]}>
      <Routes>
        <Route path="/w/:workspaceSlug/opps/:slug" element={<OppRunPage />} />
      </Routes>
    </MemoryRouter>,
  );
}

describe("OppRunPage Built from tab", () => {
  beforeEach(() => {
    getOpp.mockReset();
    getOpp.mockResolvedValue(SNAPSHOT);
    getLibraryBuildCached.mockReset();
  });

  it("offers the tab for a run built from the library, and shows the panel", async () => {
    getLibraryBuildCached.mockResolvedValue({
      found: true, run_id: "20260926-1413", superseded: false,
      generated_at: "2026-09-26T14:12:00Z", library_program_url: "", file: null,
      library_version: "2.2.1",
      program: { key: "k", name: "Smallholder Seasonal", version: "v0.7", status: "draft" },
      phases: [], open_questions: [], counts: null,
    });
    renderAt("/w/ws/opps/opp?run_id=20260926-1413");
    const tab = await screen.findByRole("button", { name: "Built from (this run)" });
    expect(getLibraryBuildCached).toHaveBeenCalledWith("ws", "opp", "20260926-1413");
    fireEvent.click(tab);
    expect(await screen.findByTestId("built-from-panel")).toHaveTextContent(
      "Smallholder Seasonal v0.7",
    );
  });

  it("has no tab for a run the library did not build", async () => {
    getLibraryBuildCached.mockResolvedValue({ found: false, reason: "not from the library" });
    renderAt("/w/ws/opps/opp?run_id=20260926-1413");
    await screen.findByRole("button", { name: /program design/i });
    await new Promise((r) => setTimeout(r, 0));
    expect(screen.queryByRole("button", { name: /built from/i })).toBeNull();
  });

  it("a ?view=built link to such a run says why instead of showing nothing", async () => {
    getLibraryBuildCached.mockResolvedValue({ found: false, reason: "not from the library" });
    renderAt("/w/ws/opps/opp?run_id=20260926-1413&view=built");
    expect(await screen.findByTestId("built-from-none")).toHaveTextContent("not from the library");
  });
});
