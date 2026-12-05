import { useCallback, useEffect, useState } from "react";
import { ChevronRight, Pause, Play, Sparkles, X } from "lucide-react";

import { DriveFileViewer } from "@/components/viewers/DriveFileViewer";
import { ProductBody } from "@/components/viewers/ProductViewer";
import {
  targetTitle,
  useViewer,
  ViewerHeading,
  type ViewerTarget,
} from "@/components/viewers/ViewerContext";
import { cn } from "@/lib/utils";

import type { Replay } from "./useReplay";

/** How long each featured output holds the screen while the replay plays. */
export const SPOTLIGHT_MS = 2250;

interface Props {
  /** What this beat made: its products, then any documents the step wrote. */
  items: readonly ViewerTarget[];
  replay: Replay;
  onClose: () => void;
  /** Products this beat PHOTOGRAPHED rather than built — Phase 6's walk
   *  through the Phase 3 apps pops them up again, with their screenshots. */
  photographed?: ReadonlySet<string>;
}

/** Stable key for an item, for tabs and the progress bar's restart. */
export function itemKey(item: ViewerTarget): string {
  return item.type === "product" ? item.product.id : `file:${item.fileId}`;
}

/**
 * The replay's "look what it just made" moment.
 *
 * When the cursor lands on the beat that built one of the run's FEATURED
 * outputs — what the public run summary puts in front of a reader: the PDD,
 * the apps, the Connect opportunity, the training pack, the chatbot, the demo
 * dashboards — it pops up over the screen, in the same viewer the flow rail
 * opens; the apps pop up again when Phase 6 photographs them. Everything
 * else a step made (its internal reports) stays in the rail. The point is
 * the audience SEES the important things appear as the run makes them.
 *
 * Playing: each product holds for {@link SPOTLIGHT_MS} while playback waits,
 * then it closes and the replay carries on. Space — or the Pause button in the
 * footer — pauses; press either again to resume. A press is a press: holding
 * Space down does nothing more (key auto-repeat is ignored). Driving by hand:
 * it stays until → (next product, then the next beat), ← (previous beat) or Esc.
 *
 * Its keys are handled on the document in the CAPTURE phase so they win over
 * the replay bar's window-level shortcuts — Esc here closes the pop-up, it
 * doesn't leave the replay.
 */
export function Spotlight({ items, replay, onClose, photographed }: Props) {
  const viewer = useViewer();
  const [index, setIndex] = useState(0);
  // Counting down only when it opened during playback; any hand on the
  // controls turns the countdown off.
  const [autoplay, setAutoplay] = useState(replay.playing);
  const item = items[index];

  // Hold the beat for as long as we're up, whether or not Play is on.
  useEffect(() => {
    replay.hold(true);
    return () => replay.hold(false);
  }, [replay]);

  const advance = useCallback(() => {
    if (index < items.length - 1) setIndex((i) => i + 1);
    else onClose();
  }, [index, items.length, onClose]);

  useEffect(() => {
    if (!autoplay) return;
    const id = window.setTimeout(advance, SPOTLIGHT_MS);
    return () => window.clearTimeout(id);
  }, [autoplay, advance]);

  // Pause holds here (stop the countdown, stop the replay); resume carries on.
  // Space and the footer's Pause/Resume button both come through here.
  const togglePause = useCallback(() => {
    if (autoplay) {
      setAutoplay(false);
      if (replay.playing) replay.toggle();
    } else {
      setAutoplay(true);
      // toggle() on the last beat starts over; there the countdown just
      // closes the pop-up instead.
      if (!replay.playing && replay.beat.index < replay.total - 1) replay.toggle();
    }
  }, [autoplay, replay]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        e.preventDefault();
        e.stopPropagation();
        onClose();
      } else if (e.key === "ArrowRight") {
        e.preventDefault();
        e.stopPropagation();
        if (index < items.length - 1) setIndex((i) => i + 1);
        else {
          onClose();
          replay.next();
        }
      } else if (e.key === "ArrowLeft") {
        e.preventDefault();
        e.stopPropagation();
        onClose();
        replay.prev();
      } else if (e.key === " ") {
        e.preventDefault();
        e.stopPropagation();
        // One toggle per press — holding Space must not flip it back and forth.
        if (e.repeat) return;
        // Space on a focused button would also click it on keyup.
        if (document.activeElement instanceof HTMLButtonElement) document.activeElement.blur();
        togglePause();
      }
    };
    document.addEventListener("keydown", onKey, true);
    return () => document.removeEventListener("keydown", onKey, true);
  }, [index, items.length, onClose, replay, togglePause]);

  if (!item || !viewer) return null;
  const isDocument = item.type === "file";
  const cue = isDocument
    ? "Just written"
    : photographed?.has(item.product.id)
      ? "Just photographed"
      : "Just built";

  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-label={`${cue}: ${targetTitle(item)}`}
      data-replay-spotlight
      className="fixed inset-0 z-40 flex items-center justify-center bg-black/60 p-4 animate-in fade-in duration-200"
      onClick={onClose}
    >
      <div
        className="flex h-[86vh] w-[min(1100px,94vw)] flex-col overflow-hidden rounded-xl border border-border bg-background shadow-2xl animate-in zoom-in-95 duration-200"
        onClick={(e) => e.stopPropagation()}
      >
        <header className="flex items-start gap-3 border-b border-border px-5 py-4">
          <div className="min-w-0 flex-1">
            <ViewerHeading
              target={item}
              eyebrow={
                <span className="inline-flex items-center gap-1.5 text-[11px] font-semibold uppercase tracking-wider text-primary">
                  <Sparkles className="h-3.5 w-3.5" /> {cue}
                  {items.length > 1 && (
                    <span className="text-muted-foreground">
                      · {index + 1} of {items.length}
                    </span>
                  )}
                </span>
              }
            />
          </div>
          <button
            type="button"
            onClick={onClose}
            className="rounded p-1 text-muted-foreground hover:bg-accent hover:text-foreground"
            aria-label="Close (Esc)"
            title="Close (Esc)"
          >
            <X className="h-4 w-4" />
          </button>
        </header>
        {items.length > 1 && (
          <nav className="flex gap-1 border-b border-border px-5 py-2" aria-label="Built on this step">
            {items.map((p, i) => (
              <button
                key={itemKey(p)}
                type="button"
                onClick={() => {
                  setAutoplay(false);
                  setIndex(i);
                }}
                className={cn(
                  "truncate rounded px-2 py-0.5 text-xs",
                  i === index
                    ? "bg-primary/15 font-medium text-primary"
                    : "text-muted-foreground hover:bg-accent",
                )}
              >
                {targetTitle(p)}
              </button>
            ))}
          </nav>
        )}
        <div className="min-h-0 flex-1 overflow-y-auto px-5 py-4">
          {item.type === "product" ? (
            <ProductBody
              product={item.product}
              run={viewer.run}
              mediaHeight="58vh"
              onTalk={viewer.talkTo}
            />
          ) : (
            <DriveFileViewer
              url={viewer.run.viewUrl(item.fileId)}
              driveLink={item.driveLink}
              mediaHeight="58vh"
            />
          )}
        </div>
        <footer className="relative flex items-center gap-3 border-t border-border px-5 py-2.5 text-[11px] text-muted-foreground">
          {autoplay && (
            <span
              key={itemKey(item)}
              className="absolute left-0 top-0 h-0.5 bg-primary"
              style={{ animation: `spotlight-progress ${SPOTLIGHT_MS}ms linear forwards` }}
            />
          )}
          <button
            type="button"
            onClick={togglePause}
            title={autoplay ? "Pause (space)" : "Resume (space)"}
            className="inline-flex items-center gap-1 rounded border border-border px-2 py-1 text-xs text-foreground hover:bg-accent"
          >
            {autoplay ? (
              <>
                <Pause className="h-3 w-3" /> Pause
              </>
            ) : (
              <>
                <Play className="h-3 w-3" /> Resume
              </>
            )}
          </button>
          <span>
            {autoplay ? "Space to pause" : "Space to resume · → next · ← back · Esc close"}
          </span>
          <button
            type="button"
            onClick={() => {
              if (index < items.length - 1) {
                setAutoplay(false);
                setIndex((i) => i + 1);
              } else {
                onClose();
                if (!autoplay) replay.next();
              }
            }}
            className="ml-auto inline-flex items-center gap-1 rounded border border-border px-2 py-1 text-xs text-foreground hover:bg-accent"
          >
            {index < items.length - 1 ? "Next" : "Continue"}
            <ChevronRight className="h-3 w-3" />
          </button>
        </footer>
      </div>
      <style>{`@keyframes spotlight-progress { from { width: 0% } to { width: 100% } }`}</style>
    </div>
  );
}
