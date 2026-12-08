import { useEffect, useMemo } from "react";
import { ChevronLeft, ChevronRight, Pause, Play, RotateCcw } from "lucide-react";

import { Button } from "canopy-ui/ui";
import type { Simulation } from "@/api/simulations";
import { cn } from "@/lib/utils";

import { eventTicks, frameTicks } from "./timeline";

export interface ScrubberProps {
  readonly sim: Simulation;
  readonly current: number;
  readonly playing: boolean;
  readonly onPick: (index: number) => void;
  readonly onToggle: () => void;
}

/**
 * The simulation's time axis: one tick per frame (clickable) and a dot per
 * event, placed by simulated day. Keyboard like replay's bar: ← → step,
 * space play/pause, R start over. Shortcuts stand down in inputs and while a
 * dialog is open.
 */
export function SimulationScrubber({ sim, current, playing, onPick, onToggle }: ScrubberProps) {
  const total = sim.frames.length;
  const frames = useMemo(() => frameTicks(sim), [sim]);
  const events = useMemo(() => eventTicks(sim), [sim]);
  const frame = sim.frames[current];
  const atStart = current <= 0;
  const atEnd = current >= total - 1;

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const target = e.target as HTMLElement | null;
      if (target && /^(INPUT|TEXTAREA|SELECT)$/.test(target.tagName)) return;
      if (target?.isContentEditable) return;
      if (document.querySelector('[role="dialog"]')) return;
      if (e.key === " ") {
        e.preventDefault();
        if (e.repeat) return;
        if (document.activeElement instanceof HTMLButtonElement) document.activeElement.blur();
        onToggle();
      } else if (e.key === "ArrowRight") {
        e.preventDefault();
        onPick(Math.min(total - 1, current + 1));
      } else if (e.key === "ArrowLeft") {
        e.preventDefault();
        onPick(Math.max(0, current - 1));
      } else if (e.key.toLowerCase() === "r" && !e.metaKey && !e.ctrlKey) {
        onPick(0);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [current, total, onPick, onToggle]);

  return (
    <div className="rounded-md border bg-card p-3" data-testid="sim-scrubber">
      <div className="flex flex-wrap items-center gap-x-3 gap-y-2">
        <div className="flex items-center gap-1">
          <Button size="icon" variant="ghost" onClick={() => onPick(0)} disabled={atStart}
            title="Start over (R)" aria-label="Start over">
            <RotateCcw className="size-4" />
          </Button>
          <Button size="icon" variant="ghost" onClick={() => onPick(current - 1)} disabled={atStart}
            title="Previous frame (←)" aria-label="Previous frame">
            <ChevronLeft className="size-4" />
          </Button>
          <Button size="sm" variant="secondary" onClick={onToggle} className="w-20"
            title="Play or pause (space)">
            {playing ? (
              <><Pause className="mr-1 size-3.5" /> Pause</>
            ) : (
              <><Play className="mr-1 size-3.5" /> {atEnd ? "Replay" : "Play"}</>
            )}
          </Button>
          <Button size="icon" variant="ghost" onClick={() => onPick(current + 1)} disabled={atEnd}
            title="Next frame (→)" aria-label="Next frame">
            <ChevronRight className="size-4" />
          </Button>
        </div>
        <span className="shrink-0 text-xs tabular-nums text-muted-foreground">
          Frame {current + 1} of {total}
        </span>
        {frame && (
          <p className="min-w-0 basis-full text-sm sm:basis-0 sm:flex-1">
            <span className="font-medium" data-testid="sim-as-of">{frame.as_of_label}</span>
            <span className="text-muted-foreground"> · </span>
            <span>{frame.label}</span>
          </p>
        )}
      </div>

      <div className="relative mx-2 mt-4 h-10" aria-label="Simulation timeline">
        <div className="absolute inset-x-0 top-3 h-1 rounded bg-muted" />
        {frames[current] && (
          <div className="absolute left-0 top-3 h-1 rounded bg-primary/60"
            style={{ width: `${frames[current].pct}%` }} />
        )}
        {events.map((t) => (
          <span key={`e${t.index}`} title={t.label}
            className="absolute top-[11px] size-1.5 -translate-x-1/2 rounded-full bg-muted-foreground/60"
            style={{ left: `${t.pct}%` }} />
        ))}
        {frames.map((t) => (
          <button key={`f${t.index}`} type="button" title={t.label}
            aria-label={t.label} aria-current={t.index === current ? "step" : undefined}
            onClick={() => onPick(t.index)}
            className={cn(
              "absolute top-0 flex -translate-x-1/2 flex-col items-center gap-1",
              "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring rounded",
            )}
            style={{ left: `${t.pct}%` }}>
            <span className={cn(
              "block size-3.5 rounded-full border-2 transition-colors",
              t.index === current ? "border-primary bg-primary"
                : t.index < current ? "border-primary bg-background" : "border-muted-foreground/50 bg-background",
            )} />
            <span className={cn("text-[10px] tabular-nums leading-none",
              t.index === current ? "font-semibold text-foreground" : "text-muted-foreground")}>
              {t.index + 1}
            </span>
          </button>
        ))}
      </div>
    </div>
  );
}
