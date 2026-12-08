import { useCallback, useEffect, useMemo, useState } from "react";
import { Link, useParams, useSearchParams } from "react-router-dom";
import { ArrowLeft } from "lucide-react";

import { fetchSimulation, type Simulation } from "@/api/simulations";
import { ErrorState, LoadingSpinner } from "@/components/opps/LoadingStates";
import { PanelCard } from "@/components/simulation/PanelCard";
import { PROVENANCE_HELP, ProvenanceBadge } from "@/components/simulation/ProvenanceBadge";
import { SimulationScrubber } from "@/components/simulation/SimulationScrubber";
import { clampFrame, eventsForFrame, followSurface } from "@/components/simulation/timeline";

const PLAY_MS = 4000;

type LoadState =
  | { kind: "loading" }
  | { kind: "error"; message: string }
  | { kind: "loaded"; sim: Simulation };

/**
 * A simulation: the programme frozen at points in (simulated) time.
 * Spec: docs/specs/2026-12-08-time-based-simulation-design.md
 *
 * URL state: `?frame=<n>` (0-based) and `?follow=<surface>`, so a link lands
 * on the same view.
 */
export default function SimulationViewerPage() {
  const { workspaceSlug = "", simId = "" } = useParams();
  const [params, setParams] = useSearchParams();
  const [state, setState] = useState<LoadState>({ kind: "loading" });
  const [playing, setPlaying] = useState(false);
  const opp = params.get("opp");

  useEffect(() => {
    let cancelled = false;
    setState({ kind: "loading" });
    fetchSimulation(workspaceSlug, simId, opp)
      .then((sim) => !cancelled && setState({ kind: "loaded", sim }))
      .catch((e: unknown) =>
        !cancelled && setState({ kind: "error", message: e instanceof Error ? e.message : String(e) }));
    return () => { cancelled = true; };
  }, [workspaceSlug, simId, opp]);

  const sim = state.kind === "loaded" ? state.sim : null;
  const total = sim?.frames.length ?? 0;
  const current = clampFrame(Number(params.get("frame") ?? 0), total);
  const follow = params.get("follow") ?? "";

  const setParam = useCallback((key: string, value: string | null) => {
    setParams((prev) => {
      const next = new URLSearchParams(prev);
      if (value === null || value === "") next.delete(key);
      else next.set(key, value);
      return next;
    }, { replace: true });
  }, [setParams]);

  const pick = useCallback((i: number) => setParam("frame", String(clampFrame(i, total))),
    [setParam, total]);
  const toggle = useCallback(() => {
    setPlaying((p) => {
      if (!p && current >= total - 1) setParam("frame", "0");
      return !p;
    });
  }, [current, total, setParam]);

  useEffect(() => {
    if (!playing) return;
    if (current >= total - 1) { setPlaying(false); return; }
    const t = window.setTimeout(() => setParam("frame", String(current + 1)), PLAY_MS);
    return () => window.clearTimeout(t);
  }, [playing, current, total, setParam]);

  const frame = sim?.frames[current];
  const changed = useMemo(() => (sim ? eventsForFrame(sim, current) : []), [sim, current]);
  const followed = useMemo(() => (sim && follow ? followSurface(sim, follow) : null), [sim, follow]);
  const phonePanels = frame?.panels.filter((p) => p.phone_image_url) ?? [];

  if (state.kind === "loading") return <Page><LoadingSpinner label="Loading the simulation…" /></Page>;
  if (state.kind === "error") return <Page><ErrorState message={state.message} /></Page>;
  if (!sim || !frame) {
    return <Page><ErrorState message="This simulation has no frames yet." /></Page>;
  }

  return (
    <Page>
      <div className="mb-3 flex min-w-0 flex-col gap-1">
        <Link to={`/w/${workspaceSlug}/simulations`}
          className="inline-flex w-fit items-center gap-1 text-xs text-muted-foreground hover:underline">
          <ArrowLeft className="size-3" /> Simulations
        </Link>
        <h1 className="break-words text-xl font-semibold">{sim.title}</h1>
        <p className="text-sm text-muted-foreground">
          {sim.opp}
          {sim.period.weeks ? ` · ${sim.period.weeks} weeks, simulated` : ""}
          {` · ${total} frames`}
        </p>
        {sim.summary && <p className="max-w-3xl break-words text-sm">{sim.summary}</p>}
        <ul className="mt-1 flex flex-wrap gap-x-4 gap-y-1 text-xs text-muted-foreground" aria-label="Provenance key">
          {(["real", "synthetic", "simulated"] as const).map((p) => (
            <li key={p} className="flex items-center gap-1.5">
              <ProvenanceBadge value={p} /> {PROVENANCE_HELP[p]}
            </li>
          ))}
        </ul>
      </div>

      <div className="sticky top-0 z-10 -mx-1 bg-background/95 px-1 pb-2 pt-1 backdrop-blur">
        <SimulationScrubber sim={sim} current={current} playing={playing} onPick={pick} onToggle={toggle} />
      </div>

      <section className="mb-4 mt-2 rounded-md border bg-card px-3 py-2" data-testid="sim-changed">
        <h2 className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">
          {current === 0 ? "Where it starts" : "What changed since the last frame"}
        </h2>
        {frame.summary && <p className="mt-1 break-words text-sm">{frame.summary}</p>}
        {changed.length > 0 ? (
          <ul className="mt-1 space-y-1">
            {changed.map((e) => (
              <li key={e.seq} className="flex min-w-0 flex-wrap items-baseline gap-x-2 text-sm">
                <span className="shrink-0 text-xs tabular-nums text-muted-foreground">{e.at_label}</span>
                <span className="min-w-0 flex-1 break-words">{e.text}</span>
                <ProvenanceBadge value={e.provenance} />
              </li>
            ))}
          </ul>
        ) : (
          !frame.summary && <p className="mt-1 text-sm text-muted-foreground">No events logged.</p>
        )}
      </section>

      <div className="mb-3 flex flex-wrap items-center gap-2 text-sm">
        <label htmlFor="sim-follow" className="text-muted-foreground">Show</label>
        <select id="sim-follow" value={follow}
          onChange={(e) => setParam("follow", e.target.value || null)}
          className="max-w-full rounded-md border bg-background px-2 py-1 text-sm">
          <option value="">Every surface at this frame</option>
          {sim.surfaces.map((s) => (
            <option key={s} value={s}>Follow “{s}” through time</option>
          ))}
        </select>
      </div>

      {followed ? (
        <div className="grid min-w-0 grid-cols-1 gap-3 md:grid-cols-2 xl:grid-cols-3" data-testid="sim-follow-grid">
          {followed.map(({ frame: f, panel }) => (
            <button key={f.index} type="button" onClick={() => pick(f.index)}
              className="min-w-0 text-left">
              {panel ? (
                <PanelCard panel={panel} heading={`${f.index + 1}. ${f.as_of_label}`}
                  highlight={f.index === current} />
              ) : (
                <div className="rounded-md border border-dashed p-4 text-xs text-muted-foreground">
                  {f.index + 1}. {f.as_of_label}: not shown at this frame.
                </div>
              )}
            </button>
          ))}
        </div>
      ) : (
        <div className="flex min-w-0 flex-col gap-4 lg:flex-row">
          <div className="grid min-w-0 flex-1 grid-cols-1 gap-3 md:grid-cols-2" data-testid="sim-panel-grid">
            {frame.panels.length === 0 && (
              <p className="text-sm text-muted-foreground">This frame has no panels.</p>
            )}
            {frame.panels.map((p) => <PanelCard key={p.surface + p.title} panel={p} />)}
          </div>
          {phonePanels.length > 0 && (
            <aside className="hidden w-[260px] shrink-0 lg:block" aria-label="Phone captures">
              <h2 className="mb-2 text-xs font-semibold uppercase tracking-wide text-muted-foreground">
                At phone width
              </h2>
              <div className="flex flex-col gap-3">
                {phonePanels.map((p) => (
                  <figure key={p.surface} className="overflow-hidden rounded-md border bg-card">
                    <a href={p.phone_image_url ?? undefined} target="_blank" rel="noreferrer">
                      <img src={p.phone_image_url ?? undefined} alt={`${p.title} at phone width`}
                        loading="lazy" className="block h-auto w-full" />
                    </a>
                    <figcaption className="flex items-center justify-between gap-2 px-2 py-1 text-xs">
                      <span className="truncate">{p.title}</span>
                      <ProvenanceBadge value={p.provenance} />
                    </figcaption>
                  </figure>
                ))}
              </div>
            </aside>
          )}
        </div>
      )}
    </Page>
  );
}

function Page({ children }: { children: React.ReactNode }) {
  return <div className="mx-auto w-full min-w-0 max-w-7xl overflow-x-hidden px-3 py-4 sm:px-6">{children}</div>;
}
