import { useEffect, useMemo, useState } from "react";
import { Camera, ExternalLink, FileJson, History, Link2, ListTree, Smartphone } from "lucide-react";

import type {
  Simulation,
  SimulationFrame,
  SimulationNumber,
  SimulationPanel,
  SimulationRegistryLink,
} from "@/api/simulations";
import { cn } from "@/lib/utils";

import { SimLinkRow } from "./SimLinkRow";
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
          <FrameDetail frame={frame} changes={changes} selfUrl={selfUrl(null)}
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

function Numbers({ numbers }: { numbers: readonly SimulationNumber[] }) {
  return (
    // A label keeps at least 7rem: a long value (an LQAS summary) wraps instead of squeezing it.
    <dl className="grid grid-cols-[minmax(7rem,1fr)_minmax(0,auto)] gap-x-3 gap-y-1 text-sm" data-testid="sim-numbers">
      {numbers.map((n) => (
        <div key={n.label} className="contents">
          <dt className="min-w-0 break-words text-muted-foreground">{n.label}</dt>
          <dd className="min-w-0 break-words text-right font-medium tabular-nums">{n.value ?? NOT_RECORDED}</dd>
        </div>
      ))}
    </dl>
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
  frame,
  changes,
  selfUrl,
  onSelectPanel,
}: {
  frame: SimulationFrame;
  changes: readonly FrameChange[];
  selfUrl: string;
  onSelectPanel: (surface: string) => void;
}) {
  return (
    <div data-testid="sim-frame-detail">
      <p className="text-[10px] font-semibold uppercase tracking-wider text-muted-foreground">
        Step {frame.index + 1} · {frame.as_of_label}
      </p>
      <h2 className="mt-1 break-words text-base font-semibold">{frame.label}</h2>
      <ManageLinks frame={frame} />
      <RanForReal frame={frame} />
      {frame.numbers.length > 0 && (
        <Section title="Numbers"><Numbers numbers={frame.numbers} /></Section>
      )}
      {changes.length > 0 && (
        <Section title="What changed" testid="sim-changed"><ChangeList changes={changes} /></Section>
      )}
      <Section title="In this step">
        {frame.panels.length ? (
          <ul className="flex flex-col gap-1">
            {frame.panels.map((p) => (
              <li key={p.surface + p.title}>
                <button type="button" onClick={() => onSelectPanel(p.surface)}
                  className="flex w-full min-w-0 items-center gap-2 rounded px-1 py-0.5 text-left hover:bg-accent">
                  <span className="flex min-w-0 flex-1 flex-col">
                    <span className="truncate">{p.title}</span>
                  </span>

                </button>
              </li>
            ))}
          </ul>
        ) : (
          <span className="text-muted-foreground">None.</span>
        )}
      </Section>
      {frame.taken_at && (
        <p className="mt-4 text-[11px] text-muted-foreground">Captured {realTime(frame.taken_at)}</p>
      )}
      <Section title="Link to this step">
        <Permalink url={selfUrl} label="This step in the workbench" />
      </Section>
    </div>
  );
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
      <ManageLinks frame={frame} />
      <RanForReal frame={frame} />

      {panel.capture_note && (
        <Section title="Note">
          <p className="break-words text-sm text-muted-foreground">{panel.capture_note}</p>
        </Section>
      )}

      <Section title="Saved copy" testid="sim-snapshot">
        {snap ? (
          <div className="flex min-w-0 flex-col gap-1">
            {snap.url ? (
              <a href={snap.url} target="_blank" rel="noreferrer"
                className="inline-flex min-w-0 items-center gap-1 break-all text-primary hover:underline">
                <History className="size-3.5 shrink-0" />
                <span className="min-w-0 break-words">{snap.label ?? snap.url}</span>
              </a>
            ) : (
              <p>{snap.label ?? "Saved run"}: link {NOT_RECORDED}</p>
            )}
            <span className="text-xs text-muted-foreground">
              A Labs saved run: the page exactly as it stood at this step · taken{" "}
              {realTime(snap.taken_at ?? frame.taken_at) || "at a time not recorded"}
            </span>
          </div>
        ) : (
          <p className="text-sm">
            None kept. The links below open the real thing as it is now, not as it was at
            this step.
          </p>
        )}
        <div className="mt-2 flex flex-wrap gap-x-3 gap-y-1 text-xs">
          {panel.image_url && (
            <a href={panel.image_url} target="_blank" rel="noreferrer"
              className="inline-flex items-center gap-1 text-muted-foreground hover:underline">
              <Camera className="size-3" /> Desktop capture
            </a>
          )}
          {panel.phone_image_url && (
            <a href={panel.phone_image_url} target="_blank" rel="noreferrer"
              className="inline-flex items-center gap-1 text-muted-foreground hover:underline">
              <Smartphone className="size-3" /> Phone capture
            </a>
          )}
          {panel.data_url && (
            <a href={panel.data_url} target="_blank" rel="noreferrer"
              className="inline-flex items-center gap-1 text-muted-foreground hover:underline">
              <FileJson className="size-3" /> Data file
            </a>
          )}
        </div>
        {panel.captured_at && (
          <p className="mt-1 text-[11px] text-muted-foreground">Captured {realTime(panel.captured_at)}</p>
        )}
        {panel.phone_image_url && panel.image_url && (
          <a href={panel.phone_image_url} target="_blank" rel="noreferrer"
            className="mt-2 block w-[160px] overflow-hidden rounded-md border bg-card">
            <img src={panel.phone_image_url} alt={`${panel.title} at phone width`} loading="lazy"
              className="block h-auto w-full" />
          </a>
        )}
      </Section>

      <Section title="Live links" testid="sim-live-links">
        {panel.links.length ? (
          <ul className="flex flex-col gap-1.5">
            {panel.links.map((l) => <SimLinkRow key={l.url + l.label} link={l} />)}
          </ul>
        ) : (
          NOT_RECORDED
        )}
      </Section>

      <Section title="Numbers">
        {panel.data_url ? (
          <DataNumbers url={panel.data_url} />
        ) : (
          NOT_RECORDED
        )}
      </Section>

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
  if (!state.rows.length) return NOT_RECORDED;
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
          {l.access && <span className="block text-[11px] font-normal text-muted-foreground">{l.access}</span>}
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
