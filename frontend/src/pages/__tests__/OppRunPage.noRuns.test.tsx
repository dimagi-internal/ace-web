import { render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { beforeEach, expect, it, vi } from "vitest";

// An opp with no runs is served through a placeholder run ("r1"). Asking for that
// run's lineage is a 404 on every visit, which the post-deploy probe reports.

const getOpp = vi.fn();
vi.mock("../../api/opps", () => ({ getOpp: (...a: unknown[]) => getOpp(...a) }));
vi.mock("../../api/oppCache", () => ({ dropOpp: vi.fn() }));
vi.mock("../../hooks/useOppSocket", () => ({
  useOppSocket: () => ({ sendDecisionEdit: vi.fn(), sendDecisionRevert: vi.fn() }),
}));
vi.mock("../../components/replay/useReplay", () => ({
  useReplay: () => ({ active: false, start: vi.fn() }),
}));
vi.mock("../../components/views/PhaseView", () => ({
  PhaseView: () => <div data-testid="phases" />,
}));
vi.mock("../../components/opps/WorkbenchHeader", () => ({ WorkbenchHeader: () => null }));
vi.mock("../../components/opps/RunsTable", () => ({ RunsTable: () => null }));
vi.mock("../../components/opps/ForkOppDialog", () => ({ ForkOppDialog: () => null }));
vi.mock("@/components/opps/ClonedToBanner", () => ({ ClonedToBanner: () => null }));
vi.mock("@/api/libraryBuild", async (orig) => ({
  ...(await orig<typeof import("@/api/libraryBuild")>()),
  getLibraryBuildCached: () => Promise.resolve({ found: false, reason: "" }),
}));
const getDecisionLineage = vi.fn();
vi.mock("@/api/lineage", async (orig) => ({
  ...(await orig<typeof import("@/api/lineage")>()),
  getDecisionLineage: (...a: unknown[]) => getDecisionLineage(...a),
}));

const { default: OppRunPage } = await import("../OppRunPage");

const snapshot = (runId: string, runs: object[], archived: string[] = []) => ({
  opp: { slug: "opp", display_name: "Opp" },
  pdd_body: "",
  runs,
  selected_run_id: null,
  archived_run_ids: archived,
  phases: [],
  current_run: {
    run_id: runId, mode: "auto", status: "complete", started_at: null,
    completed_at: null, current_phase: null, current_step: null, skill_versions: {},
    notes: "", steps: [], decisions: [],
  },
});

async function open(payload: object) {
  getOpp.mockResolvedValue(payload);
  render(
    <MemoryRouter initialEntries={["/w/ws/opps/opp"]}>
      <Routes>
        <Route path="/w/:workspaceSlug/opps/:slug" element={<OppRunPage />} />
      </Routes>
    </MemoryRouter>,
  );
  await screen.findByTestId("phases");
}

beforeEach(() => {
  getDecisionLineage.mockReset();
  getDecisionLineage.mockRejectedValue(new Error("404"));
});

it("does not ask for the lineage of an opp that has no runs", async () => {
  await open(snapshot("r1", []));
  await new Promise((r) => setTimeout(r, 0));
  expect(getDecisionLineage).not.toHaveBeenCalled();
});

it.each([
  ["a run", snapshot("20260926-1413", [{ run_id: "20260926-1413", last_actor_at: null }])],
  ["only archived runs", snapshot("20260926-1413", [], ["20260926-1413"])],
])("asks for it when the opp has %s", async (_what, payload) => {
  await open(payload);
  await waitFor(() =>
    expect(getDecisionLineage).toHaveBeenCalledWith("ws", "opp", "20260926-1413", "lineage"),
  );
});
