import { ExternalLink, FileJson, Smartphone } from "lucide-react";

import type { SimulationPanel } from "@/api/simulations";
import { cn } from "@/lib/utils";

import { PanelCaptureLines } from "./SimulationDetail";


/**
 * One surface as it looked at one frame. On a phone-width screen the 390px
 * capture is shown when the surface has one (it is what the page looks like
 * there); otherwise the desktop capture scales down. Nothing is ever wider
 * than its column.
 */
export function PanelCard({
  panel,
  heading,
  highlight = false,
  onSelect,
}: {
  panel: SimulationPanel;
  /** Shown above the title, e.g. the frame's time when following a surface. */
  heading?: string;
  highlight?: boolean;
  /** Workbench mode: clicking the card selects it (its links and files
   *  move to the details panel), instead of opening the capture. */
  onSelect?: () => void;
}) {
  const desktop = panel.image_url;
  const phone = panel.phone_image_url;
  return (
    <article
      data-testid="sim-panel"
      data-surface={panel.surface}
      data-selected={onSelect ? String(highlight) : undefined}
      onClick={onSelect}
      className={cn(
        "flex min-w-0 flex-col overflow-hidden rounded-md border bg-card",
        highlight && "ring-2 ring-primary",
        onSelect && "cursor-pointer transition hover:border-primary/60",
      )}
    >
      <header className="flex min-w-0 items-start gap-2 border-b px-3 py-2">
        <div className="min-w-0 flex-1">
          {heading && <p className="text-[11px] text-muted-foreground">{heading}</p>}
          {onSelect ? (
            <button type="button" aria-pressed={highlight}
              onClick={(e) => { e.stopPropagation(); onSelect(); }}
              className="block max-w-full truncate text-left text-sm font-semibold hover:underline"
              title={panel.title}>
              {panel.title}
            </button>
          ) : (
            <h3 className="truncate text-sm font-semibold" title={panel.title}>{panel.title}</h3>
          )}
        </div>
      </header>

      <div className="bg-muted/30">
        {desktop || phone ? (
          <>
            {desktop && (
              <Img link={!onSelect} href={desktop} className={cn("block", phone && "hidden sm:block")}>
                <img src={desktop} alt={`${panel.title} (desktop capture)`} loading="lazy"
                  className="block h-auto w-full max-w-full" />
              </Img>
            )}
            {phone && (
              <Img link={!onSelect} href={phone} className={cn("block", desktop && "sm:hidden")}>
                <img src={phone} alt={`${panel.title} (phone capture)`} loading="lazy"
                  className="mx-auto block h-auto w-full max-w-[320px]" />
              </Img>
            )}
          </>
        ) : (
          <p className="px-3 py-6 text-center text-xs text-muted-foreground">No capture for this frame.</p>
        )}
      </div>

      <div className="flex min-w-0 flex-1 flex-col gap-2 px-3 py-2 text-sm">
        {/* What this screen is (a browser page or the app on a phone) and when it was
            really captured: never left for the reader to infer from the simulated day. */}
        <PanelCaptureLines panel={panel} className="mt-0" />
        {panel.caption && <p className="break-words">{panel.caption}</p>}
        {panel.highlights.length > 0 && (
          <ul className="list-disc space-y-0.5 pl-5 text-xs text-muted-foreground">
            {panel.highlights.map((h) => <li key={h} className="break-words">{h}</li>)}
          </ul>
        )}
        {(panel.provenance_note || panel.capture_note) && (
          <p className="break-words text-xs text-muted-foreground">
            {[panel.provenance_note, panel.capture_note].filter(Boolean).join(" ")}
          </p>
        )}
        {!onSelect && <div className="mt-auto flex flex-wrap gap-x-3 gap-y-1 pt-1 text-xs">
          {panel.links.map((l) => (
            <a key={l.url} href={l.url} target="_blank" rel="noreferrer"
              className="inline-flex items-center gap-1 text-primary hover:underline">
              <ExternalLink className="size-3" /> {l.label}
            </a>
          ))}
          {panel.data_url && (
            <a href={panel.data_url} target="_blank" rel="noreferrer"
              className="inline-flex items-center gap-1 text-muted-foreground hover:underline">
              <FileJson className="size-3" /> Data
            </a>
          )}
          {phone && desktop && (
            <a href={phone} target="_blank" rel="noreferrer"
              className="hidden items-center gap-1 text-muted-foreground hover:underline sm:inline-flex">
              <Smartphone className="size-3" /> Phone view
            </a>
          )}
        </div>}
      </div>
    </article>
  );
}

/** A capture: a link to the full image, or (in workbench mode, where the
 *  card itself is the click target) a plain box. */
function Img({ link, href, className, children }: {
  link: boolean; href: string; className: string; children: React.ReactNode;
}) {
  return link ? (
    <a href={href} target="_blank" rel="noreferrer" className={className}>{children}</a>
  ) : (
    <div className={className}>{children}</div>
  );
}
