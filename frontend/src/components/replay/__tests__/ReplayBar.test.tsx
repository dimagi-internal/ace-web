import { act, render } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { EMPTY_REVEAL, NO_BEAT } from "../cursor";
import { ReplayBar } from "../ReplayBar";
import type { Replay } from "../useReplay";

function fakeReplay(): Replay {
  return {
    active: true,
    loading: true, // renders the bare shell; the keys are wired regardless
    error: null,
    timeline: null,
    beat: NO_BEAT,
    reveal: EMPTY_REVEAL,
    total: 5,
    playing: false,
    start: vi.fn(),
    stop: vi.fn(),
    toggle: vi.fn(),
    next: vi.fn(),
    prev: vi.fn(),
    restart: vi.fn(),
    goTo: vi.fn(),
    goToSkill: vi.fn(),
    goToPhase: vi.fn(() => true),
    hold: vi.fn(),
  } as unknown as Replay;
}

function space(repeat = false) {
  act(() => {
    window.dispatchEvent(new KeyboardEvent("keydown", { key: " ", repeat }));
  });
}

describe("ReplayBar keys", () => {
  it("Space toggles play/pause once per press, and holding it down does nothing more", () => {
    const replay = fakeReplay();
    render(<ReplayBar replay={replay} />);

    space();
    space(true);
    space(true);
    expect(replay.toggle).toHaveBeenCalledOnce();

    space();
    expect(replay.toggle).toHaveBeenCalledTimes(2);
  });
});
