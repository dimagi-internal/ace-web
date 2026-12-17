import { fireEvent, render, screen, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import type { LibraryBuild } from "@/api/libraryBuild";
import BUILD from "./fixtures/library-build.json";

const getLibraryBuildCached = vi.fn();
vi.mock("@/api/libraryBuild", async (orig) => ({
  ...(await orig<typeof import("@/api/libraryBuild")>()),
  getLibraryBuildCached: (...a: unknown[]) => getLibraryBuildCached(...a),
}));

const getLibraryProgram = vi.fn();
vi.mock("@/api/libraryRun", async (orig) => ({
  ...(await orig<typeof import("@/api/libraryRun")>()),
  getLibraryProgram: (...a: unknown[]) => getLibraryProgram(...a),
}));

const { BuiltFromPanel, BuiltFromStrip, BuiltFromView } = await import("../BuiltFromPanel");

function linkTo(id: string | null, label: string | null = null) {
  return {
    library_program_id: id, library_program_label: label, canopy_base_url: "",
    canopy_app: "", canopy_workspace: "", app_key: "", library_url: "", can_edit: false,
  };
}

const build = BUILD as unknown as LibraryBuild;

describe("BuiltFromPanel", () => {
  beforeEach(() => vi.clearAllMocks());

  it("leads with the program, the library version and the date, in plain words", () => {
    render(<BuiltFromPanel build={build} />);
    expect(screen.getByRole("heading", { level: 2 }).textContent).toBe("Smallholder Seasonal v0.7");
    expect(screen.getByText(/Library 2\.2\.1 · Sent 14 Dec 2026 · Replaces Smallholder Seasonal v0\.6/))
      .toBeTruthy();
    const lib = screen.getByTestId("built-from-library-link");
    expect(lib.getAttribute("href")).toBe(
      "https://canopy.dimagi.com/w/connect/apps/povgrad-library/program?program=smallholder-seasonal-v07",
    );
    expect(lib.getAttribute("target")).toBe("_blank");
    expect(screen.getByTestId("built-from-file-link").getAttribute("href")).toBe(
      "https://drive.google.com/file/d/file-1/view",
    );
    // never an internal key
    expect(document.body.textContent).not.toMatch(/community-entry|smallholder-seasonal-v07/);
  });

  it("shows the counts row", () => {
    render(<BuiltFromPanel build={build} />);
    const counts = screen.getByTestId("built-from-counts").textContent ?? "";
    expect(counts).toMatch(/16 of 17components used/);
    expect(counts).toMatch(/78settings chosen/);
    expect(counts).toMatch(/20questions still open/);
  });

  it("lists components by phase with their chosen way of running, or Not used", () => {
    render(<BuiltFromPanel build={build} />);
    const find = screen.getByTestId("built-from-phase-find");
    expect(within(find).getByText("Find")).toBeTruthy();
    expect(within(find).getByText("· Markets and services walk")).toBeTruthy();
    const support = screen.getByTestId("built-from-phase-support");
    const off = within(support).getByText("Business group formation").closest("li")!;
    expect(off.textContent).toMatch(/Not used/);
  });

  it("shows three settings per component and expands the rest", () => {
    render(<BuiltFromPanel build={build} />);
    const support = screen.getByTestId("built-from-phase-support");
    const consumption = within(support)
      .getByText("Consumption support")
      .closest("li[data-testid='built-from-component']") as HTMLElement;
    const before = within(consumption).getAllByRole("listitem").length;
    expect(before).toBe(3);
    const more = within(consumption).getByRole("button", { name: "+4 more" });
    fireEvent.click(more);
    expect(within(consumption).getAllByRole("listitem").length).toBe(7);
    expect(within(consumption).getByRole("button", { name: "Show fewer" })).toBeTruthy();
  });

  it("folds the open questions until asked", () => {
    render(<BuiltFromPanel build={build} />);
    const toggle = screen.getByRole("button", { name: /Still open in the library \(20\)/ });
    expect(screen.queryByText(/How many privacy tries/)).toBeNull();
    fireEvent.click(toggle);
    expect(screen.getByText(/How many privacy tries/)).toBeTruthy();
  });

  it("says when a later build has replaced it", () => {
    render(<BuiltFromPanel build={{ ...build, superseded: true }} />);
    expect(screen.getByText(/has since replaced this one/)).toBeTruthy();
  });

  it("renders nothing for a not-found answer", () => {
    const { container } = render(
      <BuiltFromPanel build={{ found: false, reason: "x" } as LibraryBuild} />,
    );
    expect(container.innerHTML).toBe("");
  });
});

describe("BuiltFromView (run page tab)", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    getLibraryProgram.mockResolvedValue(linkTo("smallholder-seasonal-v07"));
  });

  it("opens with one sentence naming the run and when its design was taken", async () => {
    getLibraryBuildCached.mockResolvedValue(build);
    render(<BuiltFromView workspaceSlug="ws" oppSlug="opp" runId="20261217-0038" />);
    await screen.findByTestId("built-from-panel");
    expect(screen.getByTestId("built-from-intro").textContent).toMatch(
      /^What run 20261217-0038 \(.+\) was built from: the program design as it was when Start was pressed\.$/,
    );
  });

  it("has no note when the opp is still linked to the run's program", async () => {
    getLibraryBuildCached.mockResolvedValue(build);
    render(<BuiltFromView workspaceSlug="ws" oppSlug="opp" runId="20261214-1730" />);
    await screen.findByTestId("built-from-panel");
    await new Promise((r) => setTimeout(r, 0));
    expect(getLibraryProgram).toHaveBeenCalledWith("ws", "opp");
    expect(screen.queryByTestId("built-from-linked-differs")).toBeNull();
  });

  it("notes when the Program design tab now shows a different program", async () => {
    getLibraryBuildCached.mockResolvedValue(build);
    getLibraryProgram.mockResolvedValue(linkTo("smallholder-demo", "Smallholder Seasonal (demo)"));
    render(<BuiltFromView workspaceSlug="ws" oppSlug="opp" runId="20261214-1730" />);
    expect((await screen.findByTestId("built-from-linked-differs")).textContent).toBe(
      "The Program design tab now shows Smallholder Seasonal (demo); changes there affect the next run, not this one.",
    );
  });

  it("has no note when the run was not built from the library", async () => {
    getLibraryBuildCached.mockResolvedValue({ found: false, reason: "not from the library" });
    getLibraryProgram.mockResolvedValue(linkTo("smallholder-demo", "Smallholder Seasonal (demo)"));
    render(<BuiltFromView workspaceSlug="ws" oppSlug="opp" runId="20261001-1929" />);
    await screen.findByTestId("built-from-none");
    await new Promise((r) => setTimeout(r, 0));
    expect(screen.queryByTestId("built-from-linked-differs")).toBeNull();
  });

  it("asks for the run's build and shows it", async () => {
    getLibraryBuildCached.mockResolvedValue(build);
    render(<BuiltFromView workspaceSlug="ws" oppSlug="opp" runId="20261214-1730" />);
    await screen.findByTestId("built-from-panel");
    expect(getLibraryBuildCached).toHaveBeenCalledWith("ws", "opp", "20261214-1730");
  });

  it("says plainly when the run was not built from the library", async () => {
    getLibraryBuildCached.mockResolvedValue({
      found: false, run_id: "20261001-1929",
      reason: "This run was not built from a program in the content library.",
    });
    render(<BuiltFromView workspaceSlug="ws" oppSlug="opp" runId="20261001-1929" />);
    expect((await screen.findByTestId("built-from-none")).textContent).toMatch(/not built from/);
  });
});

describe("BuiltFromStrip (Program design tab)", () => {
  beforeEach(() => vi.clearAllMocks());

  it("is one line that expands to the panel", async () => {
    getLibraryBuildCached.mockResolvedValue(build);
    render(<BuiltFromStrip workspaceSlug="ws" oppSlug="opp" />);
    const strip = await screen.findByTestId("built-from-strip");
    expect(getLibraryBuildCached).toHaveBeenCalledWith("ws", "opp", null);
    expect(strip.textContent).toBe(
      "Last build started from:Smallholder Seasonal v0.7 · library 2.2.1 · 14 Dec",
    );
    expect(screen.queryByTestId("built-from-panel")).toBeNull();
    fireEvent.click(within(strip).getByRole("button", { expanded: false }));
    expect(screen.getByTestId("built-from-panel")).toBeTruthy();
  });

  it("renders nothing before the first build", async () => {
    getLibraryBuildCached.mockResolvedValue({ found: false, reason: "none" });
    const { container } = render(<BuiltFromStrip workspaceSlug="ws" oppSlug="opp" />);
    await new Promise((r) => setTimeout(r, 0));
    expect(container.innerHTML).toBe("");
  });
});
