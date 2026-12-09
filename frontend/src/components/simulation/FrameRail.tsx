import { ChevronRight } from "lucide-react";

import type { Simulation } from "@/api/simulations";
import { cn } from "@/lib/utils";


/**
 * The simulation's steps as the workbench's left rail — the same tile look as the
 * Phases rail: one row per step (its day and a short title), the current one
 * highlighted. Nothing else: what happened and where each panel came from live in
 * the right panel.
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
    <ol className="flex flex-col gap-1.5" data-testid="sim-rail">
      {sim.frames.map((f) => {
        const selected = f.index === current;
        return (
          <li key={f.index}>
            <button
              type="button"
              data-testid="sim-rail-frame"
              aria-pressed={selected}
              aria-current={selected ? "step" : undefined}
              onClick={() => onPick(f.index)}
              className={cn(
                "group flex w-full items-start gap-2 rounded-lg border px-3 py-2 text-left transition-all",
                selected
                  ? "border-primary bg-primary/5 shadow-sm"
                  : "border-border bg-card hover:border-border/80 hover:bg-accent/40",
              )}
            >
              <span className={cn(
                "mt-0.5 flex size-5 shrink-0 items-center justify-center rounded-full text-[10px] font-semibold tabular-nums",
                selected ? "bg-primary text-primary-foreground" : "bg-muted text-muted-foreground",
              )}>
                {f.index + 1}
              </span>
              <span className="flex min-w-0 flex-col">
                <span className="text-sm font-semibold leading-snug text-foreground">{f.label}</span>
                <span className="text-[11px] tabular-nums text-muted-foreground">{f.as_of_label}</span>
              </span>
              <ChevronRight
                className={cn(
                  "ml-auto mt-0.5 h-4 w-4 shrink-0",
                  selected ? "text-foreground" : "text-muted-foreground/60 group-hover:text-foreground",
                )}
              />
            </button>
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
      Step
      <select
        data-testid="sim-frame-picker"
        value={current}
        onChange={(e) => onPick(Number(e.target.value))}
        className="w-full min-w-0 max-w-full rounded-md border bg-background px-2 py-1.5 text-sm text-foreground"
      >
        {sim.frames.map((f) => (
          <option key={f.index} value={f.index}>
            {f.index + 1}. {f.label} ({f.as_of_label})
          </option>
        ))}
      </select>
    </label>
  );
}
