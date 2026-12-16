import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes, useLocation } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";

const getLibraryProgram = vi.fn();
const setLibraryProgram = vi.fn();
const startLibraryRun = vi.fn();
vi.mock("@/api/libraryRun", async (orig) => ({
  LibraryRunRefused: (await orig<typeof import("@/api/libraryRun")>()).LibraryRunRefused,
  getLibraryProgram: (...a: unknown[]) => getLibraryProgram(...a),
  setLibraryProgram: (...a: unknown[]) => setLibraryProgram(...a),
  startLibraryRun: (...a: unknown[]) => startLibraryRun(...a),
}));

const getLibraryBuildCached = vi.fn();
const dropLibraryBuildCache = vi.fn();
vi.mock("@/api/libraryBuild", async (orig) => ({
  ...(await orig<typeof import("@/api/libraryBuild")>()),
  getLibraryBuildCached: (...a: unknown[]) => getLibraryBuildCached(...a),
  dropLibraryBuildCache: () => dropLibraryBuildCache(),
}));

const loadCanopyEmbed = vi.fn();
vi.mock("@/canopy/embedApp", () => ({
  loadCanopyEmbed: (...a: unknown[]) => loadCanopyEmbed(...a),
}));

const toastSuccess = vi.fn();
const toastError = vi.fn();
const toastWarning = vi.fn();
vi.mock("sonner", () => ({
  toast: {
    success: (...a: unknown[]) => toastSuccess(...a),
    error: (...a: unknown[]) => toastError(...a),
    warning: (...a: unknown[]) => toastWarning(...a),
  },
}));
const { LibraryRunRefused } = await import("@/api/libraryRun");

const { ProgramDesignTab, canopyTokenUrl } = await import("../ProgramDesignTab");

const LINK = {
  library_program_id: null as string | null,
  canopy_base_url: "https://canopy.example.org",
  canopy_app: "ace-web",
  canopy_workspace: "connect",
  app_key: "povgrad-library",
  library_url: "https://canopy.example.org/w/connect/apps/povgrad-library/programs",
  can_edit: true,
};

let location = "";
function Probe() {
  const l = useLocation();
  location = l.pathname + l.search;
  return null;
}

function renderTab() {
  return render(
    <MemoryRouter initialEntries={["/w/ws1/opps/opp-1?view=design"]}>
      <Routes>
        <Route
          path="/w/:workspaceSlug/opps/:slug"
          element={<><ProgramDesignTab workspaceSlug="ws1" oppSlug="opp-1" /><Probe /></>}
        />
      </Routes>
    </MemoryRouter>,
  );
}

describe("ProgramDesignTab", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    location = "";
    getLibraryBuildCached.mockResolvedValue({ found: false, reason: "No build yet." });
  });

  it("shows the picker and the library link when no program is linked", async () => {
    getLibraryProgram.mockResolvedValue({ ...LINK });
    setLibraryProgram.mockResolvedValue({ ...LINK, library_program_id: "rec-7" });
    loadCanopyEmbed.mockReturnValue(new Promise(() => {}));
    renderTab();

    await screen.findByTestId("program-picker");
    const libLink = screen.getByRole("link", { name: /open the program library on canopy/i });
    expect(libLink.getAttribute("href")).toBe(LINK.library_url);
    expect(loadCanopyEmbed).not.toHaveBeenCalled();

    fireEvent.change(screen.getByLabelText("Library program id"), { target: { value: " rec-7 " } });
    fireEvent.click(screen.getByRole("button", { name: "Link program" }));
    await waitFor(() => expect(setLibraryProgram).toHaveBeenCalledWith("ws1", "opp-1", "rec-7"));
    await screen.findByTestId("program-design");
  });

  it("does not offer linking to a role that cannot edit", async () => {
    getLibraryProgram.mockResolvedValue({ ...LINK, can_edit: false });
    renderTab();
    await screen.findByText(/cannot link a program/i);
    expect(screen.queryByRole("button", { name: "Link program" })).toBeNull();
  });

  it("mounts the library's program page with the contract's arguments", async () => {
    getLibraryProgram.mockResolvedValue({ ...LINK, library_program_id: "rec-7" });
    const mountApp = vi.fn(() => ({ setParams: vi.fn(), destroy: vi.fn() }));
    loadCanopyEmbed.mockResolvedValue({ mountApp });
    renderTab();

    await waitFor(() => expect(mountApp).toHaveBeenCalledTimes(1));
    expect(loadCanopyEmbed).toHaveBeenCalledWith("https://canopy.example.org");
    const opts = (mountApp.mock.calls[0] as unknown[])[0] as Record<string, unknown>;
    expect(opts).toMatchObject({
      baseUrl: "https://canopy.example.org",
      app: "ace-web",
      tokenUrl: canopyTokenUrl(),
      workspace: "connect",
      appKey: "povgrad-library",
      page: "program",
      params: { program: "rec-7" },
      height: "auto",
    });
    expect(opts.el).toBe(screen.getByTestId("program-frame"));
    expect(typeof opts.onEvent).toBe("function");
    expect(canopyTokenUrl()).toMatch(/\/api\/canopy\/token\?page=app$/);
  });

  it("posts start-run to the run endpoint, toasts and navigates to the run", async () => {
    getLibraryProgram.mockResolvedValue({ ...LINK, library_program_id: "rec-7" });
    const mountApp = vi.fn(() => ({ setParams: vi.fn(), destroy: vi.fn() }));
    loadCanopyEmbed.mockResolvedValue({ mountApp });
    startLibraryRun.mockResolvedValue({
      session_id: "s1", run_url: "/w/ws1/opps/opp-1?view=runs", documents: [], superseded_count: 0,
    });
    renderTab();
    await waitFor(() => expect(mountApp).toHaveBeenCalled());
    const { onEvent } = (mountApp.mock.calls[0] as unknown[])[0] as {
      onEvent: (e: { name: string; payload: unknown }) => Promise<void>;
    };

    const payload = {
      program_id: "rec-7", library_version: "v2",
      documents: [{ kind: "pdd", title: "PDD", markdown: "# x" }],
    };
    await onEvent({ name: "something-else", payload });
    expect(startLibraryRun).not.toHaveBeenCalled();

    await onEvent({ name: "start-run", payload });
    expect(startLibraryRun).toHaveBeenCalledTimes(1);
    const [ws, slug, sent, key] = startLibraryRun.mock.calls[0];
    expect([ws, slug, sent]).toEqual(["ws1", "opp-1", payload]);
    expect(typeof key).toBe("string");
    expect((key as string).length).toBeGreaterThan(8);
    expect(toastSuccess).toHaveBeenCalled();
    // the next view of the latest build must refetch, not show the old one
    expect(dropLibraryBuildCache).toHaveBeenCalled();
    await waitFor(() => expect(location).toBe("/w/ws1/opps/opp-1?view=runs"));
    // the Runs tab shows it as starting until ACE creates it
    const pending = JSON.parse(window.sessionStorage.getItem("ace:library-run-start:ws1/opp-1") ?? "null");
    expect(pending).toMatchObject({ sessionId: "s1", label: "rec-7" });
  });

  it("shows the server's sentence when the run is refused", async () => {
    getLibraryProgram.mockResolvedValue({ ...LINK, library_program_id: "rec-7" });
    const mountApp = vi.fn(() => ({ setParams: vi.fn(), destroy: vi.fn() }));
    loadCanopyEmbed.mockResolvedValue({ mountApp });
    startLibraryRun.mockRejectedValue(new Error("This opp is linked to library program other."));
    renderTab();
    await waitFor(() => expect(mountApp).toHaveBeenCalled());
    const { onEvent } = (mountApp.mock.calls[0] as unknown[])[0] as {
      onEvent: (e: { name: string; payload: unknown }) => Promise<void>;
    };
    await onEvent({ name: "start-run", payload: {} });
    expect(toastError).toHaveBeenCalledWith("This opp is linked to library program other.");
  });

  it("shows that the build is starting while the request is in flight", async () => {
    getLibraryProgram.mockResolvedValue({ ...LINK, library_program_id: "rec-7" });
    const mountApp = vi.fn(() => ({ setParams: vi.fn(), destroy: vi.fn() }));
    loadCanopyEmbed.mockResolvedValue({ mountApp });
    let finish: (v: unknown) => void = () => {};
    startLibraryRun.mockReturnValue(new Promise((r) => { finish = r; }));
    renderTab();
    await waitFor(() => expect(mountApp).toHaveBeenCalled());
    const { onEvent } = (mountApp.mock.calls[0] as unknown[])[0] as {
      onEvent: (e: { name: string; payload: unknown }) => Promise<void>;
    };
    const pending = onEvent({
      name: "start-run",
      payload: { program_id: "rec-7", program_name: "Smallholder Seasonal", program_version: "v0.7" },
    });
    expect(await screen.findByTestId("run-starting")).toHaveTextContent(
      "Starting the build run for Smallholder Seasonal v0.7",
    );
    // a second delivery while the first is in flight starts nothing
    await onEvent({ name: "start-run", payload: { program_id: "rec-7" } });
    expect(startLibraryRun).toHaveBeenCalledTimes(1);
    finish({ session_id: "s1", run_url: "/w/ws1/opps/opp-1?view=runs", documents: [], superseded_count: 0 });
    await pending;
    await waitFor(() => expect(screen.queryByTestId("run-starting")).toBeNull());
  });

  it("asks before starting a second run, and resends with force when confirmed", async () => {
    getLibraryProgram.mockResolvedValue({ ...LINK, library_program_id: "rec-7" });
    const mountApp = vi.fn(() => ({ setParams: vi.fn(), destroy: vi.fn() }));
    loadCanopyEmbed.mockResolvedValue({ mountApp });
    const sentence = "A build run for this opp started 3 minutes ago. Starting another replaces its inputs. Start another anyway?";
    startLibraryRun
      .mockRejectedValueOnce(new LibraryRunRefused(sentence, 409, "run_recently_started"))
      .mockResolvedValueOnce({ session_id: "s2", run_url: "/w/ws1/opps/opp-1?view=runs", documents: [], superseded_count: 6 });
    renderTab();
    await waitFor(() => expect(mountApp).toHaveBeenCalled());
    const { onEvent } = (mountApp.mock.calls[0] as unknown[])[0] as {
      onEvent: (e: { name: string; payload: unknown }) => Promise<void>;
    };
    await onEvent({ name: "start-run", payload: { program_id: "rec-7" } });
    expect(toastError).not.toHaveBeenCalled();
    expect(toastWarning).toHaveBeenCalledTimes(1);
    const [msg, opts] = toastWarning.mock.calls[0] as [string, { action: { label: string; onClick: () => void } }];
    expect(msg).toBe(sentence);
    expect(startLibraryRun.mock.calls[0][4]).toBe(false);
    expect(opts.action.label).toBe("Start another");
    opts.action.onClick();
    await waitFor(() => expect(startLibraryRun).toHaveBeenCalledTimes(2));
    expect(startLibraryRun.mock.calls[1][4]).toBe(true);
    await waitFor(() => expect(location).toBe("/w/ws1/opps/opp-1?view=runs"));
  });

  it("explains and links to canopy when the loader cannot load", async () => {
    getLibraryProgram.mockResolvedValue({ ...LINK, library_program_id: "rec-7" });
    loadCanopyEmbed.mockRejectedValue(new Error("canopy's embed loader could not be loaded"));
    renderTab();
    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toMatch(/could not be shown here/);
    expect(alert.querySelector("a")?.getAttribute("href")).toBe(LINK.library_url);
  });

  it("shows the latest build input above the framed library", async () => {
    getLibraryProgram.mockResolvedValue({ ...LINK, library_program_id: "rec-7" });
    loadCanopyEmbed.mockReturnValue(new Promise(() => {}));
    getLibraryBuildCached.mockResolvedValue({
      found: true, superseded: false, generated_at: "2026-12-14T17:29:26Z",
      library_program_url: "", file: null, library_version: "2.2.1",
      program: { key: "k", name: "Smallholder Seasonal", version: "v0.7", status: "draft" },
      phases: [], open_questions: [], counts: null,
    });
    renderTab();
    const strip = await screen.findByTestId("built-from-strip");
    expect(strip.textContent).toMatch(/Smallholder Seasonal v0\.7 · library 2\.2\.1 · 14 Dec/);
    expect(getLibraryBuildCached).toHaveBeenCalledWith("ws1", "opp-1", null);
  });

  it("names the linked program by its name and version, keeping the key as a detail", async () => {
    getLibraryProgram.mockResolvedValue({
      ...LINK, library_program_id: "smallholder-seasonal-v07",
      library_program_name: "Smallholder Seasonal", library_program_version: "v0.7",
      library_program_label: "Smallholder Seasonal v0.7",
    });
    loadCanopyEmbed.mockReturnValue(new Promise(() => {}));
    renderTab();
    const linked = await screen.findByTestId("linked-program");
    expect(linked.textContent).toBe("Library program Smallholder Seasonal v0.7");
    expect(linked.textContent).not.toMatch(/smallholder-seasonal-v07/);
    expect(screen.getByTitle("Library key: smallholder-seasonal-v07")).toBeTruthy();
  });

  it("falls back to the latest build's name for an opp linked before names were kept", async () => {
    getLibraryProgram.mockResolvedValue({ ...LINK, library_program_id: "smallholder-seasonal-v07" });
    loadCanopyEmbed.mockReturnValue(new Promise(() => {}));
    getLibraryBuildCached.mockResolvedValue({
      found: true, superseded: false, generated_at: "2026-12-14T17:29:26Z",
      library_program_url: "", file: null, library_version: "2.2.1",
      program: {
        key: "smallholder-seasonal-v07", name: "Smallholder Seasonal", version: "v0.7",
        status: "draft",
      },
      phases: [], open_questions: [], counts: null,
    });
    renderTab();
    await waitFor(() =>
      expect(screen.getByTestId("linked-program").textContent).toBe(
        "Library program Smallholder Seasonal v0.7",
      ),
    );
  });

  it("shows the key only when no name is known", async () => {
    getLibraryProgram.mockResolvedValue({ ...LINK, library_program_id: "rec-7" });
    loadCanopyEmbed.mockReturnValue(new Promise(() => {}));
    renderTab();
    const linked = await screen.findByTestId("linked-program");
    expect(linked.textContent).toBe("Library program rec-7");
  });
});
