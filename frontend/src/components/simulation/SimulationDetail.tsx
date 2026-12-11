import { useEffect, useMemo, useState } from "react";
import { ExternalLink, History, Link2, ListTree } from "lucide-react";

import type {
  Simulation,
  SimulationFrame,
  SimulationNumber,
  SimulationPanel,
  SimulationRegistryLink,
} from "@/api/simulations";
import { cn } from "@/lib/utils";

import { captureDate, panelCaptureLine } from "./capture";
import { compareNumbers, type NumberComparison } from "./numbers";
import { LinkStatusChip, SimLinkRow } from "./SimLinkRow";
import { changesForFrame, type FrameChange } from "./timeline";

type Tab = "detail" | "links";

const NOT_RECORDED = <span className="italic text-muted-foreground">not recorded</span>;

/**
 * The simulation workbench's right panel (StepDrawer-style): the selected
 * panel's provenance, frozen snapshot, live links, numbers and what changed —
 * or, with no panel selected, the frame's — plus an "All links" tab over
 * simulation.yaml's link registry.
 *
 * `selfUrl` is this view's own deep link (`?frame=&panel=`). It is
 * navigation only, never a snapshot: the only frozen snapshot is a Labs
 * workflow saved run (`snapshot.kind: workflow_run`).
 */
export function SimulationDetail({
  sim,
  frame,
  panel,
  selfUrl,
  onSelectPanel,
}: {
  sim: Simulation;
  frame: SimulationFrame;
  panel: SimulationPanel | null;
  selfUrl: (panel: string | null) => string;
  onSelectPanel: (surface: string | null) => void;
}) {
  const [tab, setTab] = useState<Tab>("detail");
  const changes = useMemo(() => changesForFrame(sim, frame.index), [sim, frame.index]);

  const tabCls = (active: boolean) =>
    cn(
      "-mb-px flex items-center gap-1.5 border-b-2 px-3 py-2 text-xs transition",
      active
        ? "border-primary font-medium text-foreground"
        : "border-transparent text-muted-foreground hover:text-foreground",
    );

  return (
    <div className="flex min-w-0 flex-col" data-testid="sim-detail">
      <div className="flex items-center border-b border-border pl-1 pr-2">
        <button type="button" className={tabCls(tab === "detail")} aria-pressed={tab === "detail"}
          onClick={() => setTab("detail")}>
          <ListTree className="h-3.5 w-3.5" />
          Detail
        </button>
        <button type="button" className={tabCls(tab === "links")} aria-pressed={tab === "links"}
          onClick={() => setTab("links")}>
          <Link2 className="h-3.5 w-3.5" />
          All links
          <span className="tabular-nums text-muted-foreground">({sim.links.length})</span>
        </button>
      </div>
      <div className="min-w-0 p-4">
        {tab === "links" ? (
          <AllLinks sim={sim} />
        ) : panel ? (
          <PanelDetail
            frame={frame}
            panel={panel}
            changes={changes}
            selfUrl={selfUrl(panel.surface)}
            onBackToFrame={() => onSelectPanel(null)}
          />
        ) : (
          <FrameDetail sim={sim} frame={frame} changes={changes} selfUrl={selfUrl(null)}
            onSelectPanel={onSelectPanel} />
        )}
      </div>
    </div>
  );
}

function Section({ title, children, testid }: { title: string; children: React.ReactNode; testid?: string }) {
  return (
    <section className="mt-4 first:mt-0" data-testid={testid}>
      <h3 className="mb-1.5 text-[10px] font-semibold uppercase tracking-wider text-muted-foreground">
        {title}
      </h3>
      <div className="min-w-0 text-sm">{children}</div>
    </section>
  );
}

function Numbers({ numbers, comparisons }: {
  numbers: readonly SimulationNumber[];
  /** Each number beside the same label at an earlier step (the step's own numbers only). */
  comparisons?: readonly NumberComparison[];
}) {
  const byLabel = new Map((comparisons ?? []).map((c) => [c.label, c]));
  return (
    // A label keeps at least 7rem: a long value (an LQAS summary) wraps instead of squeezing it.
    <dl className="grid grid-cols-[minmax(7rem,1fr)_minmax(0,auto)] gap-x-3 gap-y-1 text-sm" data-testid="sim-numbers">
      {numbers.map((n) => {
        const c = byLabel.get(n.label);
        return (
          <div key={n.label} className="contents">
            <dt className="min-w-0 break-words text-muted-foreground">{n.label}</dt>
            <dd className="min-w-0 break-words text-right font-medium tabular-nums">
              {n.value ?? NOT_RECORDED}
              {c?.previous && (
                <span className="block text-[11px] font-normal text-muted-foreground" data-testid="sim-number-was">
                  was {c.previous.value ?? "not recorded"} at {c.previous.as_of_label}
                  {c.delta && c.delta !== "no change" ? ` · ${c.delta}` : ""}
                </span>
              )}
            </dd>
          </div>
        );
      })}
    </dl>
  );
}

/** "Changed since Day 16": the step's numbers whose value differs from an earlier step's. */
function NumberChanges({ frames, frame, comparisons }: {
  frames: readonly SimulationFrame[];
  frame: SimulationFrame;
  comparisons: readonly NumberComparison[];
}) {
  const changed = comparisons.filter((c) => c.changed && c.previous);
  if (!changed.length) return null;
  const prev = frame.index > 0 ? frames[frame.index - 1] : null;
  return (
    <div className="mt-2" data-testid="sim-number-changes">
      <p className="text-[11px] text-muted-foreground">Changed since {prev?.as_of_label || "the last step"}</p>
      <ul className="mt-0.5 flex flex-col gap-0.5 text-sm">
        {changed.map((c) => (
          <li key={c.label} className="min-w-0 break-words">
            {c.label}: {c.previous?.value ?? "not recorded"} → {c.value ?? "not recorded"}
            {c.delta && c.delta !== "no change" && <span className="text-muted-foreground"> ({c.delta})</span>}
            {c.previous && prev && c.previous.frame_index !== prev.index && (
              <span className="text-muted-foreground"> since {c.previous.as_of_label}</span>
            )}
          </li>
        ))}
      </ul>
    </div>
  );
}

function ChangeList({ changes }: { changes: readonly FrameChange[] }) {
  return (
    <ul className="flex flex-col gap-1.5" data-testid="sim-changes">
      {changes.map((c) => (
        <li key={c.key} className="flex min-w-0 flex-wrap items-baseline gap-x-2 gap-y-0.5">
          {c.at_label && (
            <span className="shrink-0 text-[11px] tabular-nums text-muted-foreground">{c.at_label}</span>
          )}
          <span className="min-w-0 flex-1 break-words">{c.text}</span>
        </li>
      ))}
    </ul>
  );
}

function Permalink({ url, label }: { url: string; label: string }) {
  return (
    <a href={url} className="inline-flex items-center gap-1 break-all text-xs text-primary hover:underline"
      data-testid="sim-permalink">
      <Link2 className="size-3 shrink-0" /> {label}
    </a>
  );
}

function FrameDetail({
  sim,
  frame,
  changes,
  selfUrl,
}: {
  sim: Simulation;
  frame: SimulationFrame;
  changes: readonly FrameChange[];
  selfUrl: string;
  onSelectPanel: (surface: string) => void;
}) {
  const links = stepLinks(frame);
  const comparisons = compareNumbers(sim.frames, frame.index);
  const numbersChanged = comparisons.some((c) => c.changed);
  return (
    <div data-testid="sim-frame-detail">
      <p className="text-[10px] font-semibold uppercase tracking-wider text-muted-foreground">
        Step {frame.index + 1} · {frame.as_of_label}
      </p>
      <h2 className="mt-1 break-words text-base font-semibold">{frame.label}</h2>
      {frame.taken_at && (
        <p className="mt-0.5 text-xs text-muted-foreground" data-testid="sim-frame-taken-at">
          Screens captured {captureDate(frame.taken_at)}
        </p>
      )}
      {frame.summary && (
        <p className="mt-1 break-words text-sm" data-testid="sim-what-happened">{frame.summary}</p>
      )}
      <RanForReal frame={frame} />
      {frame.numbers.length > 0 && (
        <Section title="Numbers"><Numbers numbers={frame.numbers} comparisons={comparisons} /></Section>
      )}
      <ManageLinks frame={frame} />
      {links.length > 0 && (
        <Section title="Live links" testid="sim-live-links">
          <ul className="flex flex-col gap-1">{links.map((l) => <LinkLine key={l.url} link={l} />)}</ul>
        </Section>
      )}
      {(changes.length > 0 || numbersChanged) && (
        <Section title="What changed" testid="sim-changed">
          {changes.length > 0 && <ChangeList changes={changes} />}
          <NumberChanges frames={sim.frames} frame={frame} comparisons={comparisons} />
        </Section>
      )}
      <p className="mt-4"><Permalink url={selfUrl} label="Link to this step" /></p>
    </div>
  );
}

type LineLink = { label: string; url: string; blocked?: string | null; status?: string | null; checked_at?: string | null };

/** One live link on one line: the label, its checked status when recorded, and a short tag
 *  only when the reader can't open it. */
function LinkLine({ link }: { link: LineLink }) {
  return (
    <li className="flex min-w-0 items-baseline gap-2 text-sm" data-testid="sim-link-line">
      <a href={link.url} target="_blank" rel="noreferrer"
        className="inline-flex min-w-0 items-baseline gap-1 text-primary hover:underline">
        <ExternalLink className="size-3 shrink-0 self-center" />
        <span className="min-w-0 truncate" title={link.label}>{link.label}</span>
      </a>
      {link.blocked && (
        <span className="shrink-0 rounded border border-amber-600/50 px-1 text-[10px] text-amber-800 dark:text-amber-300"
          data-testid="sim-link-blocked">
          {link.blocked}
        </span>
      )}
      {link.status && <LinkStatusChip status={link.status} checkedAt={link.checked_at} />}
    </li>
  );
}

/** The step's live links, once each: its panels' links, then its gallery pages. */
export function stepLinks(frame: SimulationFrame): LineLink[] {
  const seen = new Set((frame.manage_links ?? []).map((l) => l.url));
  const out: LineLink[] = [];
  const add = (label: string, url: string | null, more: Omit<LineLink, "label" | "url">) => {
    if (!url || seen.has(url)) return;
    seen.add(url);
    out.push({ label, url, ...more });
  };
  for (const p of frame.panels) {
    for (const l of p.links) add(l.label, l.url, { blocked: l.blocked, status: l.status, checked_at: l.checked_at });
  }
  for (const g of frame.gallery ?? []) {
    add(g.title, g.url, { blocked: g.blocked, status: g.status, checked_at: g.checked_at });
  }
  return out;
}

function PanelDetail({
  frame,
  panel,
  changes,
  selfUrl,
  onBackToFrame,
}: {
  frame: SimulationFrame;
  panel: SimulationPanel;
  changes: readonly FrameChange[];
  selfUrl: string;
  onBackToFrame: () => void;
}) {
  const mine = changes.filter((c) => c.surface === panel.surface);
  const snap = panel.snapshot;

  return (
    <div data-testid="sim-panel-detail">
      <button type="button" onClick={onBackToFrame}
        className="text-[10px] font-semibold uppercase tracking-wider text-muted-foreground hover:text-foreground">
        Step {frame.index + 1} · {frame.as_of_label}
      </button>
      <div className="mt-1 flex min-w-0 items-start gap-2">
        <h2 className="min-w-0 flex-1 break-words text-base font-semibold">{panel.title}</h2>

      </div>
      {panel.caption && <p className="mt-1 break-words text-sm">{panel.caption}</p>}
      <PanelCaptureLines panel={panel} />
      <ManageLinks frame={frame} />
      <RanForReal frame={frame} />

      {panel.capture_note && (
        <Section title="Note">
          <p className="break-words text-sm text-muted-foreground">{panel.capture_note}</p>
        </Section>
      )}

      {snap?.url && (
        <Section title="Saved run" testid="sim-snapshot">
          <a href={snap.url} target="_blank" rel="noreferrer"
            className="inline-flex min-w-0 items-center gap-1 break-all text-primary hover:underline">
            <History className="size-3.5 shrink-0" />
            <span className="min-w-0 break-words">{snap.label ?? "Saved run"}</span>
          </a>
        </Section>
      )}

      {panel.links.length > 0 && (
        <Section title="Live links" testid="sim-live-links">
          <ul className="flex flex-col gap-1">{panel.links.map((l) => <LinkLine key={l.url + l.label} link={l} />)}</ul>
        </Section>
      )}

      {panel.data_url && (
        <Section title="Numbers"><DataNumbers url={panel.data_url} /></Section>
      )}

      {mine.length > 0 && (
        <Section title="What changed" testid="sim-changed"><ChangeList changes={mine} /></Section>
      )}

      <Section title="Link to this panel">
        <Permalink url={selfUrl} label="This panel at this step" />
      </Section>
    </div>
  );
}

type DataState =
  | { kind: "loading" }
  | { kind: "error" }
  | { kind: "loaded"; rows: SimulationNumber[]; more: number };

/** Flatten a panel's frozen data JSON into label/value rows: top-level
 *  scalars, one level of nesting, arrays as a count. Nothing is computed. */
export function flattenData(data: unknown, limit = 24): { rows: SimulationNumber[]; more: number } {
  const rows: SimulationNumber[] = [];
  const scalar = (v: unknown) =>
    v === null || ["string", "number", "boolean"].includes(typeof v);
  const show = (v: unknown) => (v === null ? "none" : String(v));
  const count = (n: number) => `${n} ${n === 1 ? "row" : "rows"}`;
  const walk = (obj: Record<string, unknown>, prefix: string, depth: number) => {
    for (const [k, v] of Object.entries(obj)) {
      const label = prefix ? `${prefix}.${k}` : k;
      if (scalar(v)) rows.push({ label, value: show(v) });
      else if (Array.isArray(v)) rows.push({ label, value: count(v.length) });
      else if (v && typeof v === "object" && depth < 1) walk(v as Record<string, unknown>, label, depth + 1);
    }
  };
  if (Array.isArray(data)) rows.push({ label: "rows", value: count(data.length) });
  else if (data && typeof data === "object") walk(data as Record<string, unknown>, "", 0);
  return { rows: rows.slice(0, limit), more: Math.max(0, rows.length - limit) };
}

function DataNumbers({ url }: { url: string }) {
  const [state, setState] = useState<DataState>({ kind: "loading" });
  useEffect(() => {
    let cancelled = false;
    setState({ kind: "loading" });
    fetch(url, { credentials: "same-origin" })
      .then((r) => (r.ok ? r.json() : Promise.reject(new Error(String(r.status)))))
      .then((data: unknown) => !cancelled && setState({ kind: "loaded", ...flattenData(data) }))
      .catch(() => !cancelled && setState({ kind: "error" }));
    return () => { cancelled = true; };
  }, [url]);
  if (state.kind === "loading") return <span className="text-xs text-muted-foreground">Reading the data file…</span>;
  if (state.kind === "error") return <span className="text-xs text-muted-foreground">Couldn't read the data file.</span>;
  if (!state.rows.length) return null;
  return (
    <>
      <p className="mb-1 text-[11px] text-muted-foreground">From the panel's frozen data file</p>
      <Numbers numbers={state.rows} />
      {state.more > 0 && (
        <a href={url} target="_blank" rel="noreferrer"
          className="mt-1 inline-flex items-center gap-1 text-xs text-primary hover:underline">
          <ExternalLink className="size-3" /> {state.more} more in the file
        </a>
      )}
    </>
  );
}

function AllLinks({ sim }: { sim: Simulation }) {
  const groups = useMemo(() => {
    const m = new Map<string, SimulationRegistryLink[]>();
    for (const l of sim.links) {
      const g = l.group ?? "Ungrouped";
      m.set(g, [...(m.get(g) ?? []), l]);
    }
    return [...m.entries()];
  }, [sim.links]);

  if (!groups.length) {
    return (
      <p className="text-sm text-muted-foreground" data-testid="sim-all-links">
        This simulation has no link registry ({NOT_RECORDED}). Each panel's own links are in its
        detail.
      </p>
    );
  }
  return (
    <div data-testid="sim-all-links">
      {groups.map(([group, links]) => (
        <Section key={group} title={group}>
          <ul className="flex flex-col gap-1.5">
            {links.map((l) => <SimLinkRow key={l.url + l.label} link={l} />)}
          </ul>
        </Section>
      ))}
    </div>
  );
}

/** A real capture time, readably: "9 Dec 2026, 12:50 UTC". An unparseable value is shown as written. */
export function realTime(iso: string | null | undefined): string {
  if (!iso) return "";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  const date = d.toLocaleDateString("en-GB", { day: "numeric", month: "short", year: "numeric", timeZone: "UTC" });
  const time = d.toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit", timeZone: "UTC" });
  return `${date}, ${time} UTC`;
}

/** Where a person does or watches this step's work: Connect's management pages and the Labs
 * monitor. Shown at the top of the step, never only in the all-links list. */
function ManageLinks({ frame }: { frame: SimulationFrame }) {
  const links = frame.manage_links ?? [];
  if (!links.length) return null;
  return (
    <div className="mt-2 flex flex-col gap-1" data-testid="sim-manage-links">
      <p className="text-[10px] font-semibold uppercase tracking-wider text-muted-foreground">Manage this step</p>
      {links.map((l) => (
        <a key={l.url} href={l.url} target="_blank" rel="noreferrer"
          className="block min-w-0 break-words rounded-md border border-primary/40 bg-primary/5 px-2 py-1.5 text-sm font-medium text-primary hover:bg-primary/10">
          {l.label} ↗
          {l.blocked && (
            <span className="ml-1.5 rounded border border-amber-600/50 px-1 text-[10px] font-normal text-amber-800 dark:text-amber-300">
              {l.blocked}
            </span>
          )}
          {l.status && <span className="ml-1.5"><LinkStatusChip status={l.status} checkedAt={l.checked_at} /></span>}
        </a>
      ))}
    </div>
  );
}

/** The one provenance line a step may carry: what genuinely ran through a real system. */
function RanForReal({ frame }: { frame: SimulationFrame }) {
  if (!frame.ran_for_real) return null;
  return (
    <p className="mt-2 break-words rounded-md border border-emerald-600/30 bg-emerald-600/5 px-2 py-1.5 text-sm"
      data-testid="sim-ran-for-real">
      {frame.ran_for_real}
    </p>
  );
}

/** What a captured screen is and when it was captured, in one plain line, plus who played which
 *  side when recorded. Muted and small: a note, not a tag. */
export function PanelCaptureLines({ panel, className }: { panel: SimulationPanel; className?: string }) {
  const line = panelCaptureLine(panel);
  if (!line && !panel.played_by) return null;
  return (
    <div className={cn("mt-1 text-xs text-muted-foreground", className)} data-testid="sim-capture-line">
      {line && <p className="break-words">{line}</p>}
      {panel.played_by && <p className="break-words">{panel.played_by}</p>}
    </div>
  );
}
