/**
 * Pure helpers behind the simulation workbench: where ticks sit on the
 * scrubber, and what changed between one frame and the next.
 */
import type { Simulation, SimulationEvent } from "@/api/simulations";

/** Percent along the track for a simulated day. Frames/events with no
 *  placeable day fall back to an even spread by index, so nothing is dropped
 *  from the track — but nothing is placed by a guessed date either. */
export function dayPercent(day: number | null, periodDays: number): number | null {
  if (day === null || periodDays <= 0) return null;
  return Math.max(0, Math.min(100, (day / periodDays) * 100));
}

export interface Tick {
  readonly kind: "frame" | "event";
  readonly index: number; // frame index, or event seq
  readonly pct: number;
  readonly label: string;
}

export function frameTicks(sim: Simulation): Tick[] {
  const n = sim.frames.length;
  const even = (i: number) => (n <= 1 ? 0 : (i / (n - 1)) * 100);
  // Discrete steps can share a day (two on day 1): placing them by day would stack their
  // ticks and hide one, so steps that share a day are spaced evenly instead.
  const days = sim.frames.map((f) => f.day);
  const shared = days.some((d, i) => d !== null && days.indexOf(d) !== i);
  return sim.frames.map((f, i) => ({
    kind: "frame" as const,
    index: f.index,
    pct: shared ? even(i) : (dayPercent(f.day, sim.period_days) ?? even(i)),
    label: `${f.as_of_label}: ${f.label}`,
  }));
}

export function eventTicks(sim: Simulation): Tick[] {
  const out: Tick[] = [];
  for (const e of sim.events) {
    const pct = dayPercent(e.day, sim.period_days);
    if (pct === null) continue;
    out.push({ kind: "event", index: e.seq, pct, label: `${e.at_label}: ${e.text}` });
  }
  return out;
}

export function clampFrame(index: number, total: number): number {
  if (total <= 0) return 0;
  if (!Number.isFinite(index)) return 0;
  return Math.max(0, Math.min(total - 1, Math.trunc(index)));
}

/** One line of "what changed since the last frame": a logged event or a
 *  frame-level `changes` entry (schema v2). */
export interface FrameChange {
  readonly key: string;
  readonly kind: "event" | "change";
  /** The event's simulated time; null for a frame `changes` entry. */
  readonly at_label: string | null;
  readonly surface: string;
  readonly text: string;
  readonly provenance: SimulationEvent["provenance"];
}

/**
 * What changed since the last frame: the events strictly after the previous
 * frame's `as_of`, up to and including this frame's, then the frame's own
 * `changes`. An event pinned to a frame (`frame: <dir>`) stays on that frame;
 * when either time can't be placed the server's assignment (`frame_index`)
 * decides, so an unparseable time is never placed by guesswork.
 */
export function changesForFrame(sim: Simulation, frameIndex: number): FrameChange[] {
  const frame = sim.frames[frameIndex];
  if (!frame) return [];
  const prev = frameIndex > 0 ? sim.frames[frameIndex - 1] : null;
  const inWindow = (e: SimulationEvent): boolean => {
    if (e.frame) return e.frame_index === frameIndex;
    if (e.day === null || frame.day === null || (prev && prev.day === null)) {
      return e.frame_index === frameIndex;
    }
    return (prev === null || e.day > (prev.day as number)) && e.day <= frame.day;
  };
  const out: FrameChange[] = sim.events.filter(inWindow).map((e) => ({
    key: `e${e.seq}`,
    kind: "event" as const,
    at_label: e.at_label || null,
    surface: e.surface,
    text: e.text,
    provenance: e.provenance,
  }));
  (frame.changes ?? []).forEach((c, i) => {
    out.push({
      key: `c${i}`,
      kind: "change",
      at_label: null,
      surface: c.surface,
      text: c.text,
      provenance: c.provenance,
    });
  });
  return out;
}
