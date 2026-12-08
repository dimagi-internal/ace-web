/**
 * Pure helpers behind the simulation viewer: where ticks sit on the scrubber,
 * which events belong to a frame, and one surface followed through time.
 */
import type {
  Simulation,
  SimulationEvent,
  SimulationFrame,
  SimulationPanel,
} from "@/api/simulations";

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
  return sim.frames.map((f, i) => ({
    kind: "frame" as const,
    index: f.index,
    pct: dayPercent(f.day, sim.period_days) ?? (n <= 1 ? 0 : (i / (n - 1)) * 100),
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

export function eventsForFrame(sim: Simulation, frameIndex: number): SimulationEvent[] {
  return sim.events.filter((e) => e.frame_index === frameIndex);
}

export interface FollowedPanel {
  readonly frame: SimulationFrame;
  readonly panel: SimulationPanel | null;
}

/** One surface across every frame; a frame that doesn't show it says so
 *  (panel: null) rather than being skipped, so the time axis stays honest. */
export function followSurface(sim: Simulation, surface: string): FollowedPanel[] {
  return sim.frames.map((frame) => ({
    frame,
    panel: frame.panels.find((p) => p.surface === surface) ?? null,
  }));
}

export function clampFrame(index: number, total: number): number {
  if (total <= 0) return 0;
  if (!Number.isFinite(index)) return 0;
  return Math.max(0, Math.min(total - 1, Math.trunc(index)));
}
