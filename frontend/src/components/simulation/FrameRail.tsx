import { ChevronRight } from "lucide-react";

import type { Simulation } from "@/api/simulations";
import { cn } from "@/lib/utils";

import { changesForFrame } from "./timeline";

/**
 * The simulation's frames as the workbench's left rail — the same tile look
 * as the Phases rail: one row per frame (simulated time + label), the current
 * one highlighted, its changes as sub-rows and every other frame's as dots.
 */
export function FrameRail({
  sim,
  current,
  onPick,
}: {
  sim: Simulation;
  current: number;
  onPick: (index: number) => void;
}) {
  return (
    <ol className="flex flex-col gap-2" data-testid="sim-rail">
      {sim.frames.map((f) => {
        const selected = f.index === current;
        const changes = changesForFrame(sim, f.index);
        return (
          <li key={f.index}>
            <button
              type="button"
              data-testid="sim-rail-frame"
              aria-pressed={selected}
              aria-current={selected ? "step" : undefined}
              onClick={() => onPick(f.index)}
              className={cn(
                "group flex w-full flex-col gap-1.5 rounded-lg border p-3 text-left transition-all",
                selected
                  ? "border-primary bg-primary/5 shadow-sm"
                  : "border-border bg-card hover:border-border/80 hover:bg-accent/40",
              )}
            >
              <div className="flex items-center gap-1.5">
                <span className="text-[10px] font-semibold uppercase tracking-wider text-muted-foreground">
                  Frame {f.index + 1}
                </span>
                <span className="ml-auto flex items-center gap-0.5" aria-hidden>
                  {!selected &&
                    changes.slice(0, 8).map((c) => (
                      <span key={c.key} className="size-1.5 rounded-full bg-muted-foreground/50" />
                    ))}
                </span>
                <ChevronRight
                  className={cn(
                    "h-4 w-4 shrink-0 transition-transform",
                    selected
                      ? "rotate-90 text-foreground"
                      : "text-muted-foreground/60 group-hover:text-foreground",
                  )}
                />
              </div>
              <span className="text-xs font-medium tabular-nums text-foreground">{f.as_of_label}</span>
              <span className="text-sm font-semibold leading-snug text-foreground">{f.label}</span>
              <span className="text-[11px] text-muted-foreground">
                {f.panels.length} {f.panels.length === 1 ? "panel" : "panels"} · {changes.length}{" "}
                {changes.length === 1 ? "change" : "changes"}
              </span>
            </button>
            {selected && changes.length > 0 && (
              <ul className="ml-3 mt-1 flex flex-col gap-1 border-l border-border pl-3" data-testid="sim-rail-events">
                {changes.map((c) => (
                  <li key={c.key} className="flex items-start gap-1.5 text-[11px] leading-snug text-muted-foreground">
                    <span className="mt-1 size-1.5 shrink-0 rounded-full bg-primary/60" aria-hidden />
                    <span className="min-w-0 break-words">
                      {c.at_label && <span className="tabular-nums">{c.at_label.replace(" (simulated)", "")}: </span>}
                      {c.text}
                    </span>
                  </li>
                ))}
              </ul>
            )}
          </li>
        );
      })}
    </ol>
  );
}

/** At phone width the rail collapses to this picker above the content. */
export function FramePicker({
  sim,
  current,
  onPick,
}: {
  sim: Simulation;
  current: number;
  onPick: (index: number) => void;
}) {
  return (
    <label className="flex min-w-0 flex-col gap-1 text-xs text-muted-foreground">
      Frame
      <select
        data-testid="sim-frame-picker"
        value={current}
        onChange={(e) => onPick(Number(e.target.value))}
        className="w-full min-w-0 max-w-full rounded-md border bg-background px-2 py-1.5 text-sm text-foreground"
      >
        {sim.frames.map((f) => (
          <option key={f.index} value={f.index}>
            {f.index + 1}. {f.as_of_label}: {f.label}
          </option>
        ))}
      </select>
    </label>
  );
}
