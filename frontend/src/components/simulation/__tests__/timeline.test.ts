import { describe, expect, it } from "vitest";

import { clampFrame, dayPercent, eventTicks, eventsForFrame, followSurface, frameTicks } from "../timeline";
import { SIM } from "./fixture";

describe("simulation timeline", () => {
  it("places frames by simulated day", () => {
    const ticks = frameTicks(SIM);
    expect(ticks.map((t) => Math.round(t.pct))).toEqual([3, 29, 94]);
    expect(ticks[1].label).toContain("Week 1, day 3 (simulated)");
  });

  it("never places an event with no simulated day", () => {
    expect(eventTicks(SIM).map((t) => t.index)).toEqual([0, 1]);
    expect(dayPercent(null, 35)).toBeNull();
  });

  it("lists the events that changed since the previous frame", () => {
    expect(eventsForFrame(SIM, 1).map((e) => e.text)).toEqual(["4 firms responded"]);
    expect(eventsForFrame(SIM, 2)).toEqual([]);
  });

  it("follows one surface and keeps frames that don't show it", () => {
    const f = followSurface(SIM, "monitor");
    expect(f.map((x) => x.panel?.surface ?? null)).toEqual([null, "monitor", "monitor"]);
  });

  it("clamps frame indexes", () => {
    expect(clampFrame(9, 3)).toBe(2);
    expect(clampFrame(-1, 3)).toBe(0);
    expect(clampFrame(Number.NaN, 3)).toBe(0);
    expect(clampFrame(1, 0)).toBe(0);
  });
});
