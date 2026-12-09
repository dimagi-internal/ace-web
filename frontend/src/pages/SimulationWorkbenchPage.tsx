import { useCallback, useEffect, useRef, useState } from "react";
import { Link, useParams, useSearchParams } from "react-router-dom";
import { Clock } from "lucide-react";

import { fetchSimulation, simulationPath, type Simulation } from "@/api/simulations";
import { ErrorState, LoadingSpinner } from "@/components/opps/LoadingStates";
import { FramePicker, FrameRail } from "@/components/simulation/FrameRail";
import { PanelCard } from "@/components/simulation/PanelCard";
import { SimulationDetail } from "@/components/simulation/SimulationDetail";
import { SimulationScrubber } from "@/components/simulation/SimulationScrubber";
import { clampFrame } from "@/components/simulation/timeline";

const PLAY_MS = 4000;

type LoadState =
  | { kind: "loading" }
  | { kind: "error"; message: string }
  | { kind: "loaded"; sim: Simulation };

/**
 * A simulation inside the opp workbench: `/w/<ws>/opps/<opp>/simulations/<id>`.
 * Spec: docs/specs/2026-12-08-time-based-simulation-design.md § Viewing.
 *
 * The Phases layout, with frames for phases: the LEFT rail is the frames
 * (simulated time + label, the current one highlighted, its changes as
 * sub-rows), the MIDDLE is the current frame's panels, the RIGHT is the
 * selected panel's (or frame's) details. The scrubber on top keeps play /
 * step / ← → space. At phone width the rail becomes a picker above the
 * content and the details stack below it.
 *
 * URL state: `?frame=<n>&panel=<surface>` (replace, never push), so every
 * frame and panel is a link. That link is navigation, not a snapshot: the
 * only frozen snapshots are Labs workflow saved runs (`snapshot.kind:
 * workflow_run`); every other panel is shown live, linked and labelled.
 */
export default function SimulationWorkbenchPage() {
  const { workspaceSlug = "", slug = "", simId = "" } = useParams();
  const [params, setParams] = useSearchParams();
  const [state, setState] = useState<LoadState>({ kind: "loading" });
  const [playing, setPlaying] = useState(false);

  useEffect(() => {
    let cancelled = false;
    setState({ kind: "loading" });
    fetchSimulation(workspaceSlug, simId, slug)
      .then((sim) => !cancelled && setState({ kind: "loaded", sim }))
      .catch((e: unknown) =>
        !cancelled && setState({ kind: "error", message: e instanceof Error ? e.message : String(e) }));
    return () => { cancelled = true; };
  }, [workspaceSlug, simId, slug]);

  const sim = state.kind === "loaded" ? state.sim : null;
  const total = sim?.frames.length ?? 0;
  const current = clampFrame(Number(params.get("frame") ?? 0), total);
  const frame = sim?.frames[current];
  const surface = params.get("panel");
  const panel = frame?.panels.find((p) => p.surface === surface) ?? null;

  const select = useCallback((next: { frame?: number; panel?: string | null }) => {
    setParams((prev) => {
      const q = new URLSearchParams(prev);
      if (next.frame !== undefined) q.set("frame", String(next.frame));
      if (next.panel !== undefined) {
        if (next.panel) q.set("panel", next.panel);
        else q.delete("panel");
      }
      return q;
    }, { replace: true });
  }, [setParams]);

  // Changing frame keeps the selected surface when the new frame shows it,
  // so a panel can be followed through time; otherwise back to the frame.
  const pick = useCallback((i: number) => {
    if (!sim) return;
    const idx = clampFrame(i, total);
    const keep = surface && sim.frames[idx]?.panels.some((p) => p.surface === surface);
    select({ frame: idx, panel: keep ? surface : null });
  }, [sim, total, surface, select]);

  const toggle = useCallback(() => {
    setPlaying((p) => {
      if (!p && current >= total - 1) pick(0);
      return !p;
    });
  }, [current, total, pick]);

  useEffect(() => {
    if (!playing) return;
    if (current >= total - 1) { setPlaying(false); return; }
    const t = window.setTimeout(() => pick(current + 1), PLAY_MS);
    return () => window.clearTimeout(t);
  }, [playing, current, total, pick]);

  const selfUrl = useCallback((panelSurface: string | null) => {
    const path = simulationPath(workspaceSlug, slug, simId, { frame: current, panel: panelSurface });
    return `${window.location.origin}/ace${path}`;
  }, [workspaceSlug, slug, simId, current]);

  // Below lg the details stack under the panels: bring them into view when
  // a panel is picked, or the pick looks like it did nothing.
  const detailRef = useRef<HTMLElement | null>(null);
  const revealDetails = useCallback(() => {
    if (typeof window.matchMedia !== "function") return;
    if (!window.matchMedia("(max-width: 1023px)").matches) return;
    window.setTimeout(() => detailRef.current?.scrollIntoView({ behavior: "smooth", block: "start" }), 50);
  }, []);


  if (state.kind === "loading") return <LoadingSpinner label="Loading the simulation…" />;
  if (state.kind === "error") return <ErrorState message={state.message} />;
  if (!sim || !frame) return <ErrorState message="This simulation has no frames yet." />;

  const oppHref = `/w/${workspaceSlug}/opps/${encodeURIComponent(sim.opp)}`;

  return (
    <div className="flex min-h-full w-full min-w-0 flex-col overflow-x-hidden bg-background text-foreground lg:h-full"
      data-testid="sim-workbench">
      {/* Header: the workbench header's pieces — opp identity first, then
          what this is and where in (simulated) time we are. */}
      <div className="flex min-w-0 flex-wrap items-center gap-x-3 gap-y-1.5 border-b border-border bg-card px-3 py-2 text-sm sm:px-4">
        <Link to={oppHref} className="flex min-w-0 flex-col hover:underline">
          <span className="truncate font-semibold text-foreground">{sim.opp_display_name || sim.opp}</span>
          {sim.opp_display_name && sim.opp_display_name !== sim.opp && (
            <span className="truncate text-[10px] text-muted-foreground">{sim.opp}</span>
          )}
        </Link>
        <span aria-hidden className="hidden h-5 w-px bg-border sm:block" />
        <span className="rounded border border-primary/40 bg-primary/10 px-2 py-0.5 text-[10px] font-semibold uppercase tracking-wider text-primary">
          Simulation
        </span>
        <h1 className="min-w-0 basis-full break-words font-semibold sm:basis-auto">{sim.title}</h1>
        <span className="rounded bg-muted px-2 py-0.5 text-xs text-muted-foreground">
          {sim.period.weeks ? `${sim.period.weeks} weeks · ${total} steps` : `${total} steps`}
        </span>
        <span className="inline-flex items-center gap-1 rounded bg-muted px-2 py-0.5 text-xs text-foreground"
          data-testid="sim-header-asof">
          <Clock className="size-3" /> {frame.as_of_label}
        </span>
        <Link to={`/w/${workspaceSlug}/simulations`}
          className="ml-auto text-xs text-muted-foreground hover:text-foreground hover:underline">
          All simulations
        </Link>
      </div>
      {/* One banner: the whole page is a simulation, so no date or panel repeats it. */}
      <div className="border-b border-amber-500/30 bg-amber-500/10 px-3 py-2 text-sm text-foreground sm:px-4"
        data-testid="sim-banner" role="note">
        <p className="max-w-5xl break-words">
          <span className="font-semibold">This is a simulation. </span>
          {sim.banner || "The days are simulated. Each panel says what it shows and where its data came from."}
        </p>
      </div>

      <div className="border-b border-border px-3 py-2 sm:px-4">
        <SimulationScrubber sim={sim} current={current} playing={playing} onPick={pick} onToggle={toggle} />
      </div>

      <div className="px-3 pt-3 lg:hidden">
        <FramePicker sim={sim} current={current} onPick={pick} />
      </div>

      <div className="flex min-w-0 flex-col lg:min-h-0 lg:flex-1 lg:flex-row lg:overflow-hidden"
        data-testid="sim-columns">
        <aside aria-label="Steps" data-testid="sim-rail-column"
          className="hidden w-[300px] shrink-0 overflow-y-auto border-r border-border bg-background p-4 lg:block">
          <FrameRail sim={sim} current={current} onPick={pick} />
        </aside>

        <section className="min-w-0 flex-1 lg:overflow-y-auto" aria-label="Step">
          <header className="border-b border-border bg-card/30 px-3 py-3 sm:px-6">
            <p className="text-[10px] font-semibold uppercase tracking-wider text-muted-foreground">
              Step {current + 1} of {total} · {frame.as_of_label}
            </p>
            <h2 className="mt-1 break-words text-lg font-semibold">{frame.label}</h2>
            {frame.summary && <p className="mt-1 max-w-3xl break-words text-sm">{frame.summary}</p>}
            {frame.numbers.length > 0 && (
              <ul className="mt-2 flex flex-wrap gap-2" data-testid="sim-frame-numbers">
                {frame.numbers.map((n) => (
                  <li key={n.label} className="rounded-md border bg-card px-2 py-1 text-xs">
                    <span className="text-muted-foreground">{n.label}: </span>
                    <span className="font-medium tabular-nums">{n.value ?? "not recorded"}</span>
                  </li>
                ))}
              </ul>
            )}
          </header>
          <div className="flex min-w-0 flex-col gap-4 p-3 sm:p-4 2xl:flex-row">
            <div className="grid min-w-0 flex-1 grid-cols-1 gap-3 md:grid-cols-2 lg:grid-cols-1 2xl:grid-cols-2"
              data-testid="sim-panel-grid">
              {frame.panels.length === 0 && (
                <p className="text-sm text-muted-foreground">This step has no panels.</p>
              )}
              {frame.panels.map((p) => (
                <PanelCard key={p.surface + p.title} panel={p} highlight={p.surface === panel?.surface}
                  onSelect={() => {
                    const on = p.surface !== panel?.surface;
                    select({ panel: on ? p.surface : null });
                    if (on) revealDetails();
                  }} />
              ))}
            </div>
          </div>
        </section>

        <aside aria-label="Details" data-testid="sim-detail-column" ref={detailRef}
          className="w-full min-w-0 border-t border-border bg-background lg:w-[400px] lg:shrink-0 lg:overflow-y-auto lg:border-l lg:border-t-0">
          <SimulationDetail
            key={`${current}:${panel?.surface ?? ""}`}
            sim={sim}
            frame={frame}
            panel={panel}
            selfUrl={selfUrl}
            onSelectPanel={(s) => select({ panel: s })}
          />
        </aside>
      </div>
    </div>
  );
}
