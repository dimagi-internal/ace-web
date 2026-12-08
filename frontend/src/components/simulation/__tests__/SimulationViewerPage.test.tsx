import { render, screen, waitFor, fireEvent } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { describe, expect, it, vi } from "vitest";

import { SIM } from "./fixture";

vi.mock("@/api/simulations", () => ({
  fetchSimulation: vi.fn(async () => SIM),
  listSimulations: vi.fn(async () => []),
}));

import SimulationViewerPage from "@/pages/SimulationViewerPage";

function renderAt(url: string) {
  return render(
    <MemoryRouter initialEntries={[url]}>
      <Routes>
        <Route path="/w/:workspaceSlug/simulations/:simId" element={<SimulationViewerPage />} />
      </Routes>
    </MemoryRouter>,
  );
}

describe("SimulationViewerPage", () => {
  it("opens on the frame named in the URL with its panels and what changed", async () => {
    renderAt("/w/connect/simulations/rutf-followup-4wk?frame=1");
    await waitFor(() => expect(screen.getByText("RUTF follow-up: four weeks")).toBeTruthy());
    expect(screen.getByTestId("sim-as-of").textContent).toBe("Week 1, day 3 (simulated)");
    expect(screen.getAllByTestId("sim-panel")).toHaveLength(2);
    expect(screen.getByTestId("sim-changed").textContent).toContain("4 firms responded");
  });

  it("follows one surface through every frame", async () => {
    renderAt("/w/connect/simulations/rutf-followup-4wk");
    await waitFor(() => expect(screen.getByTestId("sim-panel-grid")).toBeTruthy());
    fireEvent.change(screen.getByLabelText("Show"), { target: { value: "monitor" } });
    const grid = await screen.findByTestId("sim-follow-grid");
    expect(grid.textContent).toContain("not shown at this frame");
    expect(screen.getAllByTestId("sim-panel")).toHaveLength(2);
  });
});
