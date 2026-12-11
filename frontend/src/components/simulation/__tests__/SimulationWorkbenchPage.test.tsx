import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter, Route, Routes, useLocation, useNavigationType } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { SIM, panel } from "./fixture";

vi.mock("@/api/simulations", async (orig) => ({
  ...(await orig<typeof import("@/api/simulations")>()),
  fetchSimulation: vi.fn(async () => SIM),
  fetchPublicSimulation: vi.fn(async () => ({ ...SIM, shared: true })),
  listSimulations: vi.fn(async () => []),
  createShareLink: vi.fn(async () => "https://labs.example/ace/sims/tok123"),
  revokeShareLink: vi.fn(async () => undefined),
}));

import { OppSimulationsList } from "@/components/simulation/OppSimulations";
import PublicSimulationPage from "@/pages/PublicSimulationPage";
import SimulationRedirectPage from "@/pages/SimulationRedirectPage";
import SimulationWorkbenchPage from "@/pages/SimulationWorkbenchPage";

const BASE = "/w/connect/opps/rutf-followup-survey/simulations/rutf-followup-4wk";

function Probe() {
  const loc = useLocation();
  const nav = useNavigationType();
  return <output data-testid="loc">{`${loc.pathname}${loc.search}|${nav}`}</output>;
}

function renderAt(url: string) {
  return render(
    <MemoryRouter initialEntries={[url]}>
      <Routes>
        <Route path="/w/:workspaceSlug/opps/:slug/simulations/:simId"
          element={<><SimulationWorkbenchPage /><Probe /></>} />
        <Route path="/w/:workspaceSlug/simulations/:simId" element={<SimulationRedirectPage />} />
        <Route path="/sims/:token" element={<><PublicSimulationPage /><Probe /></>} />
      </Routes>
    </MemoryRouter>,
  );
}

const loc = () => screen.getByTestId("loc").textContent ?? "";

beforeEach(() => {
  vi.stubGlobal("fetch", vi.fn(async () =>
    new Response(JSON.stringify({ visited: 106, groups: { a: 3 }, rows: [1, 2] }), { status: 200 })));
});
afterEach(() => vi.unstubAllGlobals());

describe("SimulationWorkbenchPage", () => {
  it("lays frames out as the rail, the frame in the middle, details on the right", async () => {
    renderAt(`${BASE}?frame=1`);
    await screen.findByTestId("sim-workbench");
    const rail = screen.getAllByTestId("sim-rail-frame");
    expect(rail).toHaveLength(3);
    expect(rail.map((b) => b.getAttribute("aria-pressed"))).toEqual(["false", "true", "false"]);
    expect(rail[1].textContent).toContain("Week 1, day 3 (simulated)");
    expect(screen.getByTestId("sim-header-asof").textContent).toContain("Week 1, day 3 (simulated)");
    expect(screen.getByText("RUTF follow-up survey")).toBeTruthy();
    expect(within(screen.getByTestId("sim-panel-grid")).getAllByTestId("sim-panel")).toHaveLength(2);
    // No panel selected: the right panel is the frame's.
    const detail = screen.getByTestId("sim-frame-detail");
    // The step says when its screens were really captured, date only; no per-link access sentences.
    expect(within(detail).getByTestId("sim-frame-taken-at").textContent).toBe("Screens captured 9 Dec 2026");
    expect(detail.textContent).not.toContain("Access:");
    expect(within(detail).getByTestId("sim-numbers").textContent).toContain("106 of 207");
    // A long value wraps; it never squeezes the label to a few letters a line.
    expect(within(detail).getByTestId("sim-numbers").className).toContain("minmax(7rem,1fr)");
    expect(within(detail).getByTestId("sim-numbers").textContent).toContain("not recorded");
    expect(within(detail).getByTestId("sim-changed").textContent).toContain("4 firms responded");
    expect(within(detail).getByTestId("sim-changed").textContent).toContain("Monitor switched on");
  });

  it("reads as steps: a rail of titles with no bullets, no tags, a ran-for-real line in the details", async () => {
    const { fetchSimulation } = await import("@/api/simulations");
    vi.mocked(fetchSimulation).mockResolvedValueOnce({
      ...SIM,
      banner: "ACE played this study forward over 33 days.",
      frames: SIM.frames.map((f) => ({
        ...f,
        ran_for_real: f.index === 1 ? "Ran for real on 5 Dec: a test phone passed Learn through Connect." : "",
        manage_links: f.index === 1
          ? [{ label: "Upload and assign work areas", url: "https://connect.example/a/org/microplanning/2554/", access: "Connect org members" }]
          : [],
        panels: [panel({ source: "Real Labs page · simulated data" })],
      })),
    });
    renderAt(`${BASE}?frame=1`);
    await screen.findByTestId("sim-workbench");
    expect(screen.getByTestId("sim-banner").textContent).toContain("33 days");
    // The rail is the step titles: no event bullets under the current step.
    expect(screen.queryByTestId("sim-rail-events")).toBeNull();
    expect(screen.getByText("Step 2 of 3")).toBeTruthy();
    // The one provenance line is the step's "ran for real", in the details only; a panel
    // carries no provenance wording at all.
    const card = within(screen.getByTestId("sim-panel-grid")).getByTestId("sim-panel");
    expect(card.textContent).not.toContain("simulated data");
    expect(within(card).queryByTestId("sim-ran-for-real")).toBeNull();
    expect(within(screen.getByTestId("sim-frame-detail")).getByTestId("sim-ran-for-real").textContent).toBe(
      "Ran for real on 5 Dec: a test phone passed Learn through Connect.");
    // The step's management pages sit at the top of its details, as links.
    const manage = within(screen.getByTestId("sim-frame-detail")).getByTestId("sim-manage-links");
    expect(manage.querySelector("a")?.getAttribute("href")).toBe("https://connect.example/a/org/microplanning/2554/");
    // Who can open it is not spelled out; only a short tag when the reader can't.
    expect(manage.textContent).not.toContain("Connect org members");
    // No "At phone width" column of copies.
    expect(screen.queryByLabelText("Phone captures")).toBeNull();
  });

  it("shows every page a reviewer might open from the step: a titled gallery, enlarged on click", async () => {
    const { fetchSimulation } = await import("@/api/simulations");
    vi.mocked(fetchSimulation).mockResolvedValueOnce({
      ...SIM,
      frames: SIM.frames.map((f) => ({
        ...f,
        gallery: f.index === 1 ? [
          { title: "Connect: work areas", url: "https://connect.example/wa/", kind: "page" as const,
            image_url: "/img/g-wa.png", preview: null, note: "", blocked: "needs a Connect login" },
          { title: "Firm's list", url: "https://labs.example/firm.csv", kind: "csv" as const, image_url: null,
            preview: { columns: ["id", "lat", "lon"], rows: [["HH-0001", "11.8", "13.1"]], total_rows: 86,
              note: "batch 1" }, note: "", blocked: null },
        ] : [],
      })),
    });
    renderAt(`${BASE}?frame=1`);
    const gallery = await screen.findByTestId("sim-gallery");
    const items = within(gallery).getAllByTestId("sim-gallery-item");
    expect(items).toHaveLength(2);
    // A page: its screenshot, its live link beside the title, a short tag when it can't be opened.
    expect(within(items[0]).getByRole("img").getAttribute("src")).toBe("/img/g-wa.png");
    expect(within(items[0]).getByRole("link", { name: /Open/ }).getAttribute("href")).toBe("https://connect.example/wa/");
    expect(items[0].textContent).toContain("needs a Connect login");
    // A download: its first rows instead of a screenshot.
    const csv = within(items[1]).getByTestId("sim-csv-preview");
    expect(csv.textContent).toContain("HH-0001");
    expect(csv.textContent).toContain("First 1 of 86 rows");
    // Click to enlarge; Escape closes.
    fireEvent.click(within(items[0]).getByRole("button", { name: /Enlarge/ }));
    const box = screen.getByTestId("sim-gallery-lightbox");
    expect(within(box).getByRole("img").getAttribute("src")).toBe("/img/g-wa.png");
    fireEvent.keyDown(window, { key: "Escape" });
    expect(screen.queryByTestId("sim-gallery-lightbox")).toBeNull();
    // The right panel lists the same pages as one-line live links, tagged only when blocked.
    const live = within(screen.getByTestId("sim-frame-detail")).getByTestId("sim-live-links");
    const lines = within(live).getAllByTestId("sim-link-line");
    expect(lines.map((l) => within(l).getByRole("link").getAttribute("href"))).toContain("https://connect.example/wa/");
    expect(within(live).getAllByTestId("sim-link-blocked").map((t) => t.textContent)).toEqual(["needs a Connect login"]);
  });

  it("shows no banner and no tag when the simulation sets neither", async () => {
    renderAt(`${BASE}?frame=1`);
    await screen.findByTestId("sim-workbench");
    expect(screen.queryByTestId("sim-banner")).toBeNull();
    expect(screen.queryByTestId("sim-ran-for-real")).toBeNull();
    expect(document.querySelector("[data-provenance='simulated']")).toBeNull();
  });

  it("selecting a rail frame updates the query string by replace", async () => {
    renderAt(`${BASE}?frame=1&panel=monitor`);
    await screen.findByTestId("sim-workbench");
    // Frame 3 also shows the monitor: the selected panel is kept.
    fireEvent.click(screen.getAllByTestId("sim-rail-frame")[2]);
    await waitFor(() => expect(loc()).toBe(`${BASE}?frame=2&panel=monitor|REPLACE`));
    // Frame 1 has no monitor: back to the frame.
    fireEvent.click(screen.getAllByTestId("sim-rail-frame")[0]);
    await waitFor(() => expect(loc()).toBe(`${BASE}?frame=0|REPLACE`));
    expect(screen.getByTestId("sim-header-asof").textContent).toContain("Week 0, day 1");
  });

  it("a ?frame=&panel= deep link opens the panel: saved run, one-line live links, what changed", async () => {
    renderAt(`${BASE}?frame=1&panel=monitor`);
    const detail = await screen.findByTestId("sim-panel-detail");
    const snap = within(detail).getByTestId("sim-snapshot");
    const snapLink = within(snap).getByRole("link", { name: /Saved run 1000123/ });
    expect(snapLink.getAttribute("href")).toBe("https://labs.example/workflow/77/?run=1000123");

    // One line per live link: the label, no access sentence, no check time.
    const live = within(detail).getByTestId("sim-live-links");
    const row = within(live).getByTestId("sim-link-line");
    expect(within(row).getByRole("link").getAttribute("href")).toBe("https://labs.example/monitor/");
    expect(row.textContent).not.toContain("Access");
    expect(row.textContent).not.toContain("Checked");
    expect(within(row).queryByTestId("sim-link-blocked")).toBeNull();

    // Only this surface's changes.
    const changed = within(detail).getByTestId("sim-changed");
    expect(changed.textContent).toContain("Monitor configured");
    expect(changed.textContent).toContain("Monitor switched on");
    expect(changed.textContent).not.toContain("4 firms responded");

    // No numbers in the YAML: read from the panel's frozen data file.
    await waitFor(() => expect(within(detail).getByTestId("sim-numbers").textContent).toContain("groups.a"));
    expect(within(detail).getByTestId("sim-numbers").textContent).toContain("2 rows");
  });

  it("a panel with no saved run is shown live, and the deep link is only navigation", async () => {
    renderAt(`${BASE}?frame=1&panel=study`);
    const detail = await screen.findByTestId("sim-panel-detail");
    // No "Saved copy: None kept" line: a panel without a saved run simply has none.
    expect(within(detail).queryByTestId("sim-snapshot")).toBeNull();
    expect(detail.textContent).not.toContain("None kept");
    const self = within(detail).getByTestId("sim-permalink").getAttribute("href") ?? "";
    expect(self.endsWith(`/ace${BASE}?frame=1&panel=study`)).toBe(true);
  });

  it("a v1 panel's links still render, one line each, with no 'not recorded' filler", async () => {
    renderAt(`${BASE}?frame=0&panel=study`);
    const detail = await screen.findByTestId("sim-panel-detail");
    const row = within(detail).getByTestId("sim-link-line");
    expect(within(row).getByRole("link").getAttribute("href")).toBe("https://labs.example/plan/13567/");
    // Nothing said about what wasn't recorded.
    expect(detail.textContent).not.toContain("not recorded");
    expect(within(detail).queryByTestId("sim-snapshot")).toBeNull();
  });

  it("clicking a panel selects it", async () => {
    renderAt(`${BASE}?frame=1`);
    await screen.findByTestId("sim-workbench");
    const cards = within(screen.getByTestId("sim-panel-grid")).getAllByTestId("sim-panel");
    fireEvent.click(cards[1]);
    await waitFor(() => expect(loc()).toBe(`${BASE}?frame=1&panel=monitor|REPLACE`));
    expect(cards[1].getAttribute("data-selected")).toBe("true");
    expect(screen.getByTestId("sim-panel-detail")).toBeTruthy();
  });

  it("lists the link registry by group under All links", async () => {
    renderAt(`${BASE}?frame=1`);
    await screen.findByTestId("sim-workbench");
    fireEvent.click(screen.getByRole("button", { name: /All links/ }));
    const all = screen.getByTestId("sim-all-links");
    expect(all.textContent).toContain("Labs");
    expect(all.textContent).toContain("Connect");
    const rows = within(all).getAllByTestId("sim-link");
    expect(rows.map((r) => r.querySelector("[data-provenance]")?.textContent ?? null))
      .toEqual([null, "real"]);
    expect(rows[1].textContent).toContain("needs access");
  });

  it("at phone width the rail collapses to a picker and the details stack below", async () => {
    renderAt(`${BASE}?frame=0`);
    await screen.findByTestId("sim-workbench");
    const railCol = screen.getByTestId("sim-rail-column");
    expect(railCol.className).toMatch(/(^|\s)hidden(\s|$)/);
    expect(railCol.className).toContain("lg:block");
    const picker = screen.getByTestId("sim-frame-picker") as HTMLSelectElement;
    expect(picker.closest(".lg\\:hidden")).toBeTruthy();
    const cols = screen.getByTestId("sim-columns");
    expect(cols.className).toContain("flex-col");
    expect(cols.className).toContain("lg:flex-row");
    expect(screen.getByTestId("sim-detail-column").className).toContain("w-full");
    expect(screen.getByTestId("sim-workbench").className).toContain("overflow-x-hidden");
    fireEvent.change(picker, { target: { value: "2" } });
    await waitFor(() => expect(loc()).toBe(`${BASE}?frame=2|REPLACE`));
  });
});

describe("what a screen is and when it was captured", () => {
  it("says it under each capture and in the panel detail, with who played which side", async () => {
    const { fetchSimulation } = await import("@/api/simulations");
    vi.mocked(fetchSimulation).mockResolvedValueOnce({
      ...SIM,
      frames: SIM.frames.map((f) => f.index !== 1 ? f : {
        ...f,
        panels: [panel({ surface: "web", title: "Maryam's view", shown_on: "browser", screen: "Connect Web",
          signed_in_as: "ACE Test 5", captured_at: "2026-12-10T09:00:00Z",
          played_by: "ACE played the worker's side; the coach replies are the live AI coach" }),
        panel({ surface: "plain", title: "Plain", captured_at: "2026-12-10T09:00:00Z" })],
      }),
    });
    renderAt(`${BASE}?frame=1&panel=web`);
    await screen.findByTestId("sim-workbench");
    const [web, plain] = within(screen.getByTestId("sim-panel-grid")).getAllByTestId("sim-panel");
    const line = within(web).getByTestId("sim-capture-line");
    expect(line.textContent).toContain("Connect Web in a browser, signed in as ACE Test 5 · captured 10 Dec 2026");
    expect(line.textContent).toContain("ACE played the worker's side");
    expect(within(plain).getByTestId("sim-capture-line").textContent).toBe("Captured 10 Dec 2026");
    const detail = screen.getByTestId("sim-panel-detail");
    expect(within(detail).getByTestId("sim-capture-line").textContent).toContain("Connect Web in a browser");
  });
});

describe("numbers compared with the previous step", () => {
  it("shows what each number was, the change, and lists the changed ones under What changed", async () => {
    const { fetchSimulation } = await import("@/api/simulations");
    vi.mocked(fetchSimulation).mockResolvedValueOnce({
      ...SIM,
      frames: SIM.frames.map((f) => ({
        ...f,
        numbers: f.index === 0 ? [{ label: "Visited", value: "94 of 207" }, { label: "Coverage", value: "40%" }]
          : f.index === 1 ? [{ label: "Visited", value: "106 of 207" }, { label: "Coverage", value: "40%" }]
          : f.numbers,
      })),
    });
    renderAt(`${BASE}?frame=1`);
    const detail = await screen.findByTestId("sim-frame-detail");
    const was = within(detail).getAllByTestId("sim-number-was").map((w) => w.textContent);
    expect(was[0]).toBe("was 94 of 207 at Week 0, day 1 (simulated) · +12");
    expect(was[1]).toBe("was 40% at Week 0, day 1 (simulated)");
    const changed = within(detail).getByTestId("sim-number-changes");
    expect(changed.textContent).toContain("Changed since Week 0, day 1 (simulated)");
    expect(changed.textContent).toContain("Visited: 94 of 207 → 106 of 207 (+12)");
    expect(changed.textContent).not.toContain("Coverage");
  });
});

describe("the read-only share link", () => {
  it("a member who may share creates, copies and turns off the link", async () => {
    const api = await import("@/api/simulations");
    vi.mocked(api.fetchSimulation).mockResolvedValueOnce({ ...SIM, can_share: true, share_url: null });
    renderAt(`${BASE}?frame=1`);
    await screen.findByTestId("sim-workbench");
    fireEvent.click(screen.getByRole("button", { name: /Share/ }));
    const panelEl = screen.getByTestId("sim-share-panel");
    expect(panelEl.textContent).toContain("Anyone with this link can view this simulation");
    fireEvent.click(within(panelEl).getByRole("button", { name: "Create read-only link" }));
    await waitFor(() => expect((screen.getByTestId("sim-share-url") as HTMLInputElement).value)
      .toBe("https://labs.example/ace/sims/tok123"));
    expect(api.createShareLink).toHaveBeenCalledWith("connect", "rutf-followup-4wk", "rutf-followup-survey");
    const writeText = vi.fn(async () => undefined);
    Object.assign(navigator, { clipboard: { writeText } });
    fireEvent.click(screen.getByRole("button", { name: "Copy" }));
    await waitFor(() => expect(writeText).toHaveBeenCalledWith("https://labs.example/ace/sims/tok123"));
    fireEvent.click(screen.getByRole("button", { name: "Turn off link" }));
    await waitFor(() => expect(screen.queryByTestId("sim-share-url")).toBeNull());
    expect(api.revokeShareLink).toHaveBeenCalled();
    expect(screen.getByRole("button", { name: "Create read-only link" })).toBeTruthy();
  });

  it("is not offered to someone who can't share", async () => {
    renderAt(`${BASE}?frame=1`);
    await screen.findByTestId("sim-workbench");
    expect(screen.queryByTestId("sim-share")).toBeNull();
    expect(screen.getByRole("link", { name: "All simulations" })).toBeTruthy();
  });

  it("the public page shows the workbench read-only, with no members' controls", async () => {
    renderAt("/sims/tok123?frame=1");
    await screen.findByTestId("sim-workbench");
    expect(screen.getByTestId("sim-public")).toBeTruthy();
    expect(screen.getByText("RUTF follow-up: four weeks")).toBeTruthy();
    expect(within(screen.getByTestId("sim-panel-grid")).getAllByTestId("sim-panel")).toHaveLength(2);
    expect(screen.queryByTestId("sim-share")).toBeNull();
    expect(screen.queryByRole("link", { name: "All simulations" })).toBeNull();
    expect(screen.queryByRole("link", { name: /RUTF follow-up survey/ })).toBeNull();
    expect(document.querySelector("meta[name='robots']")?.getAttribute("content")).toContain("noindex");
    const self = within(screen.getByTestId("sim-frame-detail")).getByTestId("sim-permalink").getAttribute("href");
    expect(self?.endsWith("/ace/sims/tok123?frame=1")).toBe(true);
  });
});

describe("the retired viewer address", () => {
  it("redirects into the opp's workbench, keeping the frame", async () => {
    renderAt("/w/connect/simulations/rutf-followup-4wk?frame=2&follow=monitor");
    await waitFor(() => expect(loc()).toBe(`${BASE}?frame=2&panel=monitor|REPLACE`));
  });
});

describe("OppSimulationsList", () => {
  it("lists each simulation's title and period, linking to the workbench", () => {
    render(
      <MemoryRouter>
        <OppSimulationsList workspaceSlug="connect" sims={[SIM]} />
      </MemoryRouter>,
    );
    const link = screen.getByRole("link", { name: /RUTF follow-up: four weeks/ });
    expect(link.getAttribute("href")).toBe(BASE);
    expect(link.textContent).toContain("4 weeks, simulated · from week 0");
  });
});
