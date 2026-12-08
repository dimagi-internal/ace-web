import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { Clock } from "lucide-react";

import { listSimulations, simulationPath, type SimulationSummary } from "@/api/simulations";

/** One opp's simulations (`ACE/<opp>/simulations/`), fetched once per opp.
 *  null while loading or when the read failed — the opp page never blocks
 *  on it. */
export function useOppSimulations(workspaceSlug: string, oppSlug: string): SimulationSummary[] | null {
  const [sims, setSims] = useState<SimulationSummary[] | null>(null);
  useEffect(() => {
    if (!workspaceSlug || !oppSlug) return;
    let cancelled = false;
    setSims(null);
    listSimulations(workspaceSlug, oppSlug)
      .then((s) => !cancelled && setSims(s))
      .catch(() => !cancelled && setSims(null));
    return () => { cancelled = true; };
  }, [workspaceSlug, oppSlug]);
  return sims;
}

export function periodLabel(s: SimulationSummary): string {
  const weeks = s.period.weeks ? `${s.period.weeks} weeks, simulated` : "period not recorded";
  return s.period.start ? `${weeks} · from ${s.period.start}` : weeks;
}

/** The opp page's Simulations list: each simulation's title and period,
 *  linking to its workbench view. */
export function OppSimulationsList({
  workspaceSlug,
  sims,
}: {
  workspaceSlug: string;
  sims: readonly SimulationSummary[];
}) {
  if (!sims.length) return null;
  return (
    <section id="simulations" className="border-t border-border px-6 py-4" data-testid="opp-simulations">
      <h2 className="mb-2 text-[10px] font-semibold uppercase tracking-wider text-muted-foreground">
        Simulations
      </h2>
      <ul className="grid grid-cols-1 gap-2 md:grid-cols-2">
        {sims.map((s) => (
          <li key={s.id}>
            <Link to={simulationPath(workspaceSlug, s.opp, s.id)}
              className="block min-w-0 rounded-md border bg-card px-3 py-2 hover:border-primary">
              <span className="block break-words text-sm font-semibold">{s.title}</span>
              <span className="mt-0.5 flex items-center gap-1 text-xs text-muted-foreground">
                <Clock className="size-3 shrink-0" /> {periodLabel(s)} · {s.frame_count} frames
              </span>
            </Link>
          </li>
        ))}
      </ul>
    </section>
  );
}
