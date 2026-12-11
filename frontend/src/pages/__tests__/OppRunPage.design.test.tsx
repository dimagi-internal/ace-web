import { fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";

// The page only has to offer the tab and hand it the opp; the tab is tested
// on its own (components/opps/__tests__/ProgramDesignTab.test.tsx).

const getOpp = vi.fn();
vi.mock("../../api/opps", () => ({ getOpp: (...a: unknown[]) => getOpp(...a) }));
vi.mock("../../api/oppCache", () => ({ dropOpp: vi.fn() }));
vi.mock("../../hooks/useOppSocket", () => ({
  useOppSocket: () => ({ sendDecisionEdit: vi.fn(), sendDecisionRevert: vi.fn() }),
}));
vi.mock("../../hooks/useOppCostRollup", () => ({ useOppCostRollup: () => null }));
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

describe("OppRunPage Program design tab", () => {
  beforeEach(() => {
    getOpp.mockReset();
    getOpp.mockResolvedValue(SNAPSHOT);
  });

  it("offers a Program design tab and renders it for ?view=design", async () => {
    renderAt("/w/ws/opps/opp?run_id=20260926-1413&view=design");
    expect(await screen.findByTestId("design-tab")).toHaveTextContent("ws/opp");
    expect(screen.getByRole("button", { name: /program design/i })).toBeInTheDocument();
  });

  it("switches to it from the tab strip", async () => {
    renderAt("/w/ws/opps/opp?run_id=20260926-1413");
    fireEvent.click(await screen.findByRole("button", { name: /program design/i }));
    expect(await screen.findByTestId("design-tab")).toBeInTheDocument();
  });
});
