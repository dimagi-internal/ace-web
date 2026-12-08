import { useEffect, useState } from "react";
import { Link, useParams } from "react-router-dom";

import { listSimulations, type SimulationSummary } from "@/api/simulations";
import { EmptyState, ErrorState, LoadingSpinner } from "@/components/opps/LoadingStates";

type LoadState =
  | { kind: "loading" }
  | { kind: "error"; message: string }
  | { kind: "loaded"; sims: SimulationSummary[] };

/** Every time-based simulation in the workspace's Drive
 *  (`ACE/<opp>/simulations/<sim-id>/`). */
export default function SimulationListPage() {
  const { workspaceSlug = "" } = useParams();
  const [state, setState] = useState<LoadState>({ kind: "loading" });

  useEffect(() => {
    let cancelled = false;
    listSimulations(workspaceSlug)
      .then((sims) => !cancelled && setState({ kind: "loaded", sims }))
      .catch((e: unknown) =>
        !cancelled && setState({ kind: "error", message: e instanceof Error ? e.message : String(e) }));
    return () => { cancelled = true; };
  }, [workspaceSlug]);

  return (
    <div className="mx-auto w-full min-w-0 max-w-5xl px-3 py-4 sm:px-6">
      <h1 className="text-xl font-semibold">Simulations</h1>
      <p className="mb-4 text-sm text-muted-foreground">
        A programme played forward over a period and frozen at points in time. Every panel says
        whether it is real, synthetic or simulated.
      </p>
      {state.kind === "loading" && <LoadingSpinner label="Looking for simulations…" />}
      {state.kind === "error" && <ErrorState message={state.message} />}
      {state.kind === "loaded" && state.sims.length === 0 && (
        <EmptyState title="No simulations yet"
          description="ACE's simulation-build skill writes them to ACE/<opp>/simulations/." />
      )}
      {state.kind === "loaded" && state.sims.length > 0 && (
        <ul className="grid grid-cols-1 gap-3 md:grid-cols-2" data-testid="sim-list">
          {state.sims.map((s) => (
            <li key={`${s.opp}/${s.id}`}>
              <Link to={`/w/${workspaceSlug}/simulations/${encodeURIComponent(s.id)}?opp=${encodeURIComponent(s.opp)}`}
                className="block min-w-0 rounded-md border bg-card p-4 hover:border-primary">
                <h2 className="break-words font-semibold">{s.title}</h2>
                <p className="mt-1 text-xs text-muted-foreground">
                  {s.opp}
                  {s.period.weeks ? ` · ${s.period.weeks} weeks` : ""} · {s.frame_count} frames
                  {s.surfaces.length ? ` · ${s.surfaces.length} surfaces` : ""}
                </p>
                {s.summary && <p className="mt-2 line-clamp-3 break-words text-sm">{s.summary}</p>}
              </Link>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
