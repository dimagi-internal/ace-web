import { describe, expect, it } from "vitest";

import type { SimulationFrame } from "@/api/simulations";

import { compareNumbers, numberDelta, parseNumber } from "../numbers";

describe("parseNumber", () => {
  it("reads percents, plain numbers, X of Y, currency and a counted noun", () => {
    expect(parseNumber("42%")).toEqual({ n: 42, unit: "percent" });
    expect(parseNumber(" 1,204 ")).toEqual({ n: 1204, unit: "plain" });
    expect(parseNumber("106 of 207")).toEqual({ n: 106, unit: "of" });
    expect(parseNumber("$1,200.50")).toEqual({ n: 1200.5, unit: "currency:$" });
    expect(parseNumber("86 households")).toEqual({ n: 86, unit: "suffix:households" });
  });

  it("is null for anything that is not one number", () => {
    expect(parseNumber(null)).toBeNull();
    expect(parseNumber("on track")).toBeNull();
    expect(parseNumber("3 of 5 lots pass; 2 fail")).toBeNull();
  });
});

describe("numberDelta", () => {
  it("is points between percents and a signed count otherwise", () => {
    expect(numberDelta("52%", "42%")).toBe("+10 pts");
    expect(numberDelta("106 of 207", "94 of 207")).toBe("+12");
    expect(numberDelta("80", "92")).toBe("−12");
    expect(numberDelta("80", "80")).toBe("no change");
  });

  it("is null when the two are not the same kind of number", () => {
    expect(numberDelta("52%", "40")).toBeNull();
    expect(numberDelta("106 of 207", "100")).toBeNull();
    expect(numberDelta("$5", "€4")).toBeNull();
    expect(numberDelta("n/a", "4")).toBeNull();
  });
});

function f(index: number, as_of_label: string, numbers: { label: string; value: string | null }[]): SimulationFrame {
  return {
    index, dir: `0${index}`, as_of: as_of_label, as_of_label, day: index, label: `Step ${index}`,
    summary: "", taken_at: null, numbers, changes: [], panels: [], missing: false, event_seqs: [],
  };
}

describe("compareNumbers", () => {
  const frames = [
    f(0, "Day 1", [{ label: "Visited", value: "10 of 200" }, { label: "Coverage", value: "5%" }]),
    f(1, "Day 8", [{ label: "Visited", value: "40 of 200" }]),
    f(2, "Day 16", [{ label: "Visited", value: "40 of 200" }, { label: "Coverage", value: "20%" }, { label: "New", value: "3" }]),
  ];

  it("compares each label with the most recent earlier step that has it", () => {
    const [visited, coverage, fresh] = compareNumbers(frames, 2);
    expect(visited.previous).toEqual({ value: "40 of 200", as_of_label: "Day 8", frame_index: 1 });
    expect(visited.changed).toBe(false);
    expect(visited.delta).toBe("no change");
    // Skips a step that does not report it.
    expect(coverage.previous?.as_of_label).toBe("Day 1");
    expect(coverage.delta).toBe("+15 pts");
    expect(coverage.changed).toBe(true);
    expect(fresh.previous).toBeNull();
    expect(fresh.changed).toBe(false);
  });

  it("has nothing to compare at the first step", () => {
    expect(compareNumbers(frames, 0).every((c) => c.previous === null)).toBe(true);
    expect(compareNumbers(frames, 9)).toEqual([]);
  });
});
