import { describe, expect, it } from "vitest";

import { changesForFrame, clampFrame, dayPercent, eventTicks, frameTicks } from "../timeline";
import { SIM } from "./fixture";

describe("simulation timeline", () => {
  it("places frames by simulated day", () => {
    const ticks = frameTicks(SIM);
    expect(ticks.map((t) => Math.round(t.pct))).toEqual([3, 29, 94]);
    expect(ticks[1].label).toContain("Week 1, day 3 (simulated)");
  });

  it("never places an event with no simulated day", () => {
    expect(eventTicks(SIM).map((t) => t.index)).toEqual([0, 1, 3, 4]);
    expect(dayPercent(null, 35)).toBeNull();
  });

  it("what changed: events strictly after the previous frame, up to this one, then frame changes", () => {
    // Frame 0 takes everything up to its day, plus the event pinned to it.
    expect(changesForFrame(SIM, 0).map((c) => c.text)).toEqual(["Quarter drawn", "Pinned note"]);
    // Frame 1: day 1 < d <= 10 — includes the event on its own day — then
    // the frame's own `changes` (no simulated time of their own).
    const f1 = changesForFrame(SIM, 1);
    expect(f1.map((c) => c.text)).toEqual(["4 firms responded", "Monitor configured", "Monitor switched on"]);
    expect(f1[2]).toMatchObject({ kind: "change", at_label: null, surface: "monitor" });
    // Nothing after frame 1's day up to frame 2's; the unplaceable and the
    // pinned event are never placed by their (missing or later) time.
    expect(changesForFrame(SIM, 2)).toEqual([]);
    expect(changesForFrame(SIM, 9)).toEqual([]);
  });

  it("clamps frame indexes", () => {
    expect(clampFrame(9, 3)).toBe(2);
    expect(clampFrame(-1, 3)).toBe(0);
    expect(clampFrame(Number.NaN, 3)).toBe(0);
    expect(clampFrame(1, 0)).toBe(0);
  });
});

describe("steps that share a day", () => {
  it("are spaced evenly so no tick hides another", async () => {
    const { frameTicks } = await import("../timeline");
    const { SIM } = await import("./fixture");
    const sim = { ...SIM, frames: SIM.frames.map((f, i) => ({ ...f, day: i === 2 ? 10 : 1 })) };
    const pcts = frameTicks(sim).map((t) => t.pct);
    expect(new Set(pcts).size).toBe(pcts.length);
    expect(pcts).toEqual([0, 50, 100]);
  });
});

describe("realTime", () => {
  it("reads an ISO time as a date and UTC clock time", async () => {
    const { realTime } = await import("../SimulationDetail");
    expect(realTime("2026-12-09T12:50:05.716000+00:00")).toBe("9 Dec 2026, 12:50 UTC");
    expect(realTime("not a time")).toBe("not a time");
    expect(realTime(null)).toBe("");
  });
});
