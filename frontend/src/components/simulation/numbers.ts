/**
 * Pure helpers for comparing a step's numbers with earlier steps'. Numbers are
 * authored text (`[{label, value}]`), so a delta is computed only when both
 * values parse to the same kind of number; anything else is shown as written.
 */
import type { SimulationFrame } from "@/api/simulations";

export interface ParsedNumber {
  readonly n: number;
  /** "percent", "plain", "of" ("X of Y" compares X), "currency:<prefix>" or "suffix:<word>". */
  readonly unit: string;
}

const NUM = String.raw`[+-]?\d[\d,]*(?:\.\d+)?`;
const RE_PERCENT = new RegExp(`^(${NUM})\\s*%$`);
const RE_OF = new RegExp(`^(${NUM})\\s+of\\s+${NUM}(?:\\s+[A-Za-z][A-Za-z\\s-]*)?$`, "i");
const RE_CURRENCY = new RegExp(`^([^\\d\\s+\\-.,%]{1,4})\\s?(${NUM})$`);
const RE_SUFFIX = new RegExp(`^(${NUM})\\s+([A-Za-z][A-Za-z\\s-]*)$`);
const RE_PLAIN = new RegExp(`^(${NUM})$`);

const toNum = (s: string) => Number(s.replace(/,/g, ""));

/** The number in an authored value, with its unit; null when it isn't one. */
export function parseNumber(value: string | null | undefined): ParsedNumber | null {
  if (value == null) return null;
  const v = value.trim();
  let m: RegExpMatchArray | null;
  if ((m = v.match(RE_PERCENT))) return { n: toNum(m[1]), unit: "percent" };
  if ((m = v.match(RE_OF))) return { n: toNum(m[1]), unit: "of" };
  if ((m = v.match(RE_PLAIN))) return { n: toNum(m[1]), unit: "plain" };
  if ((m = v.match(RE_CURRENCY))) return { n: toNum(m[2]), unit: `currency:${m[1].toUpperCase()}` };
  if ((m = v.match(RE_SUFFIX))) return { n: toNum(m[1]), unit: `suffix:${m[2].trim().toLowerCase()}` };
  return null;
}

function fmt(n: number): string {
  const r = Math.round(n * 100) / 100;
  return r.toLocaleString("en-GB", { maximumFractionDigits: 2 });
}

/** "+10 pts" between two percents, "+12" otherwise, "no change" when equal; null when
 *  the two values are not the same kind of number. */
export function numberDelta(current: string | null, previous: string | null): string | null {
  const a = parseNumber(current);
  const b = parseNumber(previous);
  if (!a || !b || a.unit !== b.unit) return null;
  const d = a.n - b.n;
  if (d === 0) return "no change";
  const sign = d > 0 ? "+" : "−";
  return `${sign}${fmt(Math.abs(d))}${a.unit === "percent" ? " pts" : ""}`;
}

export interface NumberComparison {
  readonly label: string;
  readonly value: string | null;
  /** The most recent EARLIER step that has a number with this label; null when none. */
  readonly previous: {
    readonly value: string | null;
    readonly as_of_label: string;
    readonly frame_index: number;
  } | null;
  readonly delta: string | null;
  /** The value differs from the earlier one (as written). */
  readonly changed: boolean;
}

/** Each of the step's numbers beside the same label at the most recent earlier step. */
export function compareNumbers(
  frames: readonly SimulationFrame[], frameIndex: number,
): NumberComparison[] {
  const frame = frames[frameIndex];
  if (!frame) return [];
  return frame.numbers.map((num) => {
    let previous: NumberComparison["previous"] = null;
    for (let i = frameIndex - 1; i >= 0 && !previous; i--) {
      const hit = frames[i]?.numbers.find((x) => x.label === num.label);
      if (hit) previous = { value: hit.value, as_of_label: frames[i].as_of_label, frame_index: i };
    }
    const changed = previous !== null && (previous.value ?? "").trim() !== (num.value ?? "").trim();
    return {
      label: num.label,
      value: num.value,
      previous,
      delta: previous ? numberDelta(num.value, previous.value) : null,
      changed,
    };
  });
}
