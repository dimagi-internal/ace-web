import { act, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";

import { PendingRunRow } from "../PendingRunRow";
import {
  libraryRunArrived,
  readLibraryRun,
  rememberLibraryRun,
  runIdTime,
  PENDING_FORGET_MS,
} from "../pendingLibraryRun";

const START = "2026-12-14T17:29:10Z";
const remember = (startedAt = START) =>
  rememberLibraryRun("ws1", "opp-1", { sessionId: "s1", label: "Smallholder Seasonal v0.7", startedAt });

afterEach(() => window.sessionStorage.clear());

describe("pendingLibraryRun", () => {
  it("reads a run id as its UTC start minute", () => {
    expect(runIdTime("20261214-1730")).toBe(Date.UTC(2026, 11, 14, 17, 30));
    expect(runIdTime("20261214-1730-fork")).toBe(Date.UTC(2026, 11, 14, 17, 30));
    expect(runIdTime("custom-run")).toBeNull();
  });

  it("a run counts as arrived only when it started at (or just before) the remembered start", () => {
    const run = { sessionId: "s1", label: "x", startedAt: START };
    expect(libraryRunArrived(run, ["20261001-1929"])).toBe(false);
    expect(libraryRunArrived(run, ["20261001-1929", "20261214-1730"])).toBe(true);
    // the run id is to the minute and the docs are written first
    expect(libraryRunArrived(run, ["20261214-1728"])).toBe(true);
    expect(libraryRunArrived(run, ["20261214-1720"])).toBe(false);
  });

  it("forgets a start that is hours old", () => {
    remember();
    expect(readLibraryRun("ws1", "opp-1", Date.parse(START) + 1000)).not.toBeNull();
    expect(readLibraryRun("ws1", "opp-1", Date.parse(START) + PENDING_FORGET_MS + 1)).toBeNull();
    expect(window.sessionStorage.getItem("ace:library-run-start:ws1/opp-1")).toBeNull();
  });
});

describe("PendingRunRow", () => {
  it("shows the run as starting until it is in the list, then forgets it", () => {
    remember(new Date().toISOString());
    const { rerender } = render(<PendingRunRow workspaceSlug="ws1" oppSlug="opp-1" runIds={["20261001-1929"]} />);
    expect(screen.getByTestId("pending-run")).toHaveTextContent("Build run starting");
    expect(screen.getByTestId("pending-run")).toHaveTextContent("Smallholder Seasonal v0.7");
    const later = new Date(Date.now() + 60_000);
    const id = `${later.getUTCFullYear()}${String(later.getUTCMonth() + 1).padStart(2, "0")}${String(later.getUTCDate()).padStart(2, "0")}-${String(later.getUTCHours()).padStart(2, "0")}${String(later.getUTCMinutes()).padStart(2, "0")}`;
    act(() => rerender(<PendingRunRow workspaceSlug="ws1" oppSlug="opp-1" runIds={["20261001-1929", id]} />));
    expect(screen.queryByTestId("pending-run")).toBeNull();
    expect(readLibraryRun("ws1", "opp-1")).toBeNull();
  });

  it("says it is late after twenty minutes, and can be hidden", () => {
    remember(new Date(Date.now() - 25 * 60_000).toISOString());
    render(<PendingRunRow workspaceSlug="ws1" oppSlug="opp-1" runIds={[]} />);
    expect(screen.getByTestId("pending-run")).toHaveTextContent("Build run not here yet");
    fireEvent.click(screen.getByRole("button", { name: "Hide this notice" }));
    expect(screen.queryByTestId("pending-run")).toBeNull();
    expect(readLibraryRun("ws1", "opp-1")).toBeNull();
  });

  it("shows nothing when no run was started here", () => {
    render(<PendingRunRow workspaceSlug="ws1" oppSlug="opp-1" runIds={[]} />);
    expect(screen.queryByTestId("pending-run")).toBeNull();
  });
});
