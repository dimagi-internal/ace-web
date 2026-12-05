import { act, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { ViewerTarget } from "@/components/viewers/ViewerContext";

// The pop-up renders nothing without a viewer; give it a minimal one so the
// footer's Pause/Resume button is on screen.
vi.mock("@/components/viewers/ViewerContext", async (orig) => ({
  ...(await orig<typeof import("@/components/viewers/ViewerContext")>()),
  useViewer: () => ({ run: { viewUrl: (id: string) => `/view/${id}` }, talkTo: () => {} }),
  ViewerHeading: () => null,
}));
vi.mock("@/components/viewers/DriveFileViewer", () => ({ DriveFileViewer: () => null }));

import { SPOTLIGHT_MS, Spotlight } from "../Spotlight";
import type { Replay } from "../useReplay";

const ITEMS = [{ type: "file", fileId: "f1", name: "pdd.md" }] as unknown as ViewerTarget[];

/** Just enough of a Replay for the pop-up's keys; `toggle` flips `playing`. */
function fakeReplay(index = 0, total = 5) {
  const r = {
    playing: true,
    beat: { index },
    total,
    hold: vi.fn(),
    next: vi.fn(),
    prev: vi.fn(),
    toggle: vi.fn(() => {
      r.playing = !r.playing;
    }),
  };
  return r;
}

function space(repeat = false) {
  act(() => {
    document.dispatchEvent(new KeyboardEvent("keydown", { key: " ", repeat }));
  });
}

describe("Spotlight", () => {
  beforeEach(() => vi.useFakeTimers());
  afterEach(() => vi.useRealTimers());

  it("Space pauses, and Space again resumes the replay", () => {
    const replay = fakeReplay();
    const onClose = vi.fn();
    render(<Spotlight items={ITEMS} replay={replay as unknown as Replay} onClose={onClose} />);

    space();
    expect(replay.playing).toBe(false);
    act(() => vi.advanceTimersByTime(SPOTLIGHT_MS * 2));
    expect(onClose).not.toHaveBeenCalled();

    space();
    expect(replay.playing).toBe(true);
    act(() => vi.advanceTimersByTime(SPOTLIGHT_MS));
    expect(onClose).toHaveBeenCalledOnce();
  });

  it("resuming on the last beat lets the countdown close it instead of starting over", () => {
    const replay = fakeReplay(4, 5);
    const onClose = vi.fn();
    render(<Spotlight items={ITEMS} replay={replay as unknown as Replay} onClose={onClose} />);

    space();
    space();
    expect(replay.toggle).toHaveBeenCalledOnce();
    act(() => vi.advanceTimersByTime(SPOTLIGHT_MS));
    expect(onClose).toHaveBeenCalledOnce();
  });

  it("holding Space down toggles once — auto-repeat is ignored", () => {
    const replay = fakeReplay();
    render(<Spotlight items={ITEMS} replay={replay as unknown as Replay} onClose={vi.fn()} />);

    space();
    space(true);
    space(true);
    space(true);
    expect(replay.toggle).toHaveBeenCalledOnce();
    expect(replay.playing).toBe(false);
  });

  it("the footer's Pause button pauses, and Resume carries on", () => {
    const replay = fakeReplay();
    const onClose = vi.fn();
    render(<Spotlight items={ITEMS} replay={replay as unknown as Replay} onClose={onClose} />);

    fireEvent.click(screen.getByRole("button", { name: /pause/i }));
    expect(replay.playing).toBe(false);
    act(() => vi.advanceTimersByTime(SPOTLIGHT_MS * 2));
    expect(onClose).not.toHaveBeenCalled();

    fireEvent.click(screen.getByRole("button", { name: /resume/i }));
    expect(replay.playing).toBe(true);
    act(() => vi.advanceTimersByTime(SPOTLIGHT_MS));
    expect(onClose).toHaveBeenCalledOnce();
  });
});
