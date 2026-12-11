import { useEffect, useState } from "react";
import { ExternalLink, X } from "lucide-react";

import type { SimulationGalleryItem, SimulationPreview } from "@/api/simulations";

import { LinkStatusChip } from "./SimLinkRow";

/**
 * Every page a reviewer might click into from a step, as it looked when the simulation reached
 * that step: a screenshot of each page, or the first rows of each download. Each card is titled,
 * opens its capture large on click, and keeps its live link beside the title (Jon, 2026-12-09:
 * "wouldn't it make sense to have a screen shot of anything we might want to click in to").
 */
export function StepGallery({ items }: { items: readonly SimulationGalleryItem[] }) {
  const [open, setOpen] = useState<SimulationGalleryItem | null>(null);
  if (!items.length) return null;
  return (
    <section aria-label="Pages from this step" data-testid="sim-gallery" className="min-w-0">
      <h3 className="mb-2 text-[10px] font-semibold uppercase tracking-wider text-muted-foreground">
        Pages you can open from this step, as they were at this step
      </h3>
      <ul className="grid min-w-0 grid-cols-1 gap-3 md:grid-cols-2 2xl:grid-cols-3">
        {items.map((g) => (
          <li key={g.title + (g.url ?? "")} data-testid="sim-gallery-item" data-kind={g.kind}
            className="flex min-w-0 flex-col overflow-hidden rounded-md border bg-card">
            <header className="flex min-w-0 items-start gap-2 border-b px-3 py-2">
              <span className="min-w-0 flex-1 break-words text-sm font-semibold">{g.title}</span>
              {g.url && (
                <a href={g.url} target="_blank" rel="noreferrer" title="Open the live page"
                  className="inline-flex shrink-0 items-center gap-1 text-xs text-primary hover:underline">
                  <ExternalLink className="size-3" /> Open
                </a>
              )}
              {g.url && g.status && <LinkStatusChip status={g.status} checkedAt={g.checked_at} />}
            </header>
            <button type="button" onClick={() => setOpen(g)} aria-label={`Enlarge ${g.title}`}
              className="block min-w-0 bg-muted/30 text-left hover:opacity-90">
              {g.kind === "csv" && g.preview ? (
                <CsvPreview preview={g.preview} compact />
              ) : g.image_url ? (
                <img src={g.image_url} alt={g.title} loading="lazy"
                  className="block max-h-[320px] w-full object-cover object-top" />
              ) : (
                <p className="px-3 py-6 text-center text-xs text-muted-foreground">No capture.</p>
              )}
            </button>
            {(g.note || g.blocked) && (
              <p className="break-words px-3 py-1.5 text-[11px] text-muted-foreground">
                {g.blocked && (
                  <span className="mr-1.5 rounded border border-amber-600/50 px-1 py-px text-amber-800 dark:text-amber-300">
                    {g.blocked}
                  </span>
                )}
                {g.note}
              </p>
            )}
          </li>
        ))}
      </ul>
      {open && <Lightbox item={open} onClose={() => setOpen(null)} />}
    </section>
  );
}

function Lightbox({ item, onClose }: { item: SimulationGalleryItem; onClose: () => void }) {
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);
  return (
    <div role="dialog" aria-modal="true" aria-label={item.title} data-testid="sim-gallery-lightbox"
      className="fixed inset-0 z-50 flex flex-col bg-black/70 p-2 sm:p-6" onClick={onClose}>
      <div className="mx-auto flex max-h-full w-full max-w-6xl min-w-0 flex-col overflow-hidden rounded-md bg-card"
        onClick={(e) => e.stopPropagation()}>
        <header className="flex min-w-0 items-center gap-2 border-b px-3 py-2">
          <span className="min-w-0 flex-1 break-words text-sm font-semibold">{item.title}</span>
          {item.url && (
            <a href={item.url} target="_blank" rel="noreferrer"
              className="inline-flex shrink-0 items-center gap-1 text-xs text-primary hover:underline">
              <ExternalLink className="size-3" /> Open the live page
            </a>
          )}
          <button type="button" onClick={onClose} aria-label="Close" className="shrink-0 p-1 hover:opacity-70">
            <X className="size-4" />
          </button>
        </header>
        <div className="min-h-0 overflow-auto">
          {item.kind === "csv" && item.preview ? (
            <CsvPreview preview={item.preview} />
          ) : item.image_url ? (
            <img src={item.image_url} alt={item.title} className="block h-auto w-full" />
          ) : null}
        </div>
      </div>
    </div>
  );
}

/** A download's first rows, as a table that scrolls inside its own box. */
export function CsvPreview({ preview, compact = false }: { preview: SimulationPreview; compact?: boolean }) {
  const rows = compact ? preview.rows.slice(0, 6) : preview.rows;
  return (
    <div className="min-w-0" data-testid="sim-csv-preview">
      <div className="max-w-full overflow-x-auto">
        <table className="w-full border-collapse text-[11px] tabular-nums">
          <thead>
            <tr>
              {preview.columns.map((c) => (
                <th key={c} className="whitespace-nowrap border-b bg-muted px-2 py-1 text-left font-semibold">{c}</th>
              ))}
            </tr>
          </thead>
          <tbody>
            {rows.map((r, i) => (
              <tr key={i}>
                {r.map((v, j) => (
                  <td key={j} className="whitespace-nowrap border-b border-border/50 px-2 py-0.5">{v}</td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <p className="px-2 py-1 text-[10px] text-muted-foreground">
        {rows.length ? `First ${rows.length} of ${preview.total_rows} rows` : "No rows yet"}
        {preview.note ? ` · ${preview.note}` : ""}
      </p>
    </div>
  );
}
