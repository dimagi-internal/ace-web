import { useCallback, useEffect, useState } from "react";
import { useParams } from "react-router-dom";

import { fetchPublicSimulation, type Simulation } from "@/api/simulations";
import { ErrorState, LoadingSpinner } from "@/components/opps/LoadingStates";
import { SimulationWorkbench } from "@/components/simulation/SimulationWorkbench";

type LoadState =
  | { kind: "loading" }
  | { kind: "error"; message: string }
  | { kind: "loaded"; sim: Simulation };

/**
 * A simulation opened from its read-only share link: `/sims/<token>`, no
 * sign-in (under PublicLayout, so no TopNav). The same workbench as members
 * see, without the members' header pieces (no opp link, no Share, no list).
 * Kept out of search engines: `noindex` here and `X-Robots-Tag` on the API.
 */
export default function PublicSimulationPage() {
  const { token = "" } = useParams();
  const [state, setState] = useState<LoadState>({ kind: "loading" });

  useEffect(() => {
    const meta = document.createElement("meta");
    meta.name = "robots";
    meta.content = "noindex, nofollow";
    document.head.appendChild(meta);
    return () => { meta.remove(); };
  }, []);

  useEffect(() => {
    let cancelled = false;
    setState({ kind: "loading" });
    fetchPublicSimulation(token)
      .then((sim) => !cancelled && setState({ kind: "loaded", sim }))
      .catch((e: unknown) =>
        !cancelled && setState({ kind: "error", message: e instanceof Error ? e.message : String(e) }));
    return () => { cancelled = true; };
  }, [token]);

  const selfPath = useCallback((at: { frame: number; panel: string | null }) => {
    const q = new URLSearchParams({ frame: String(at.frame) });
    if (at.panel) q.set("panel", at.panel);
    return `/sims/${encodeURIComponent(token)}?${q.toString()}`;
  }, [token]);

  return (
    <div className="flex h-screen min-h-0 flex-col" data-testid="sim-public">
      {state.kind === "loading" && <LoadingSpinner label="Loading the simulation…" />}
      {state.kind === "error" && <ErrorState message={state.message} />}
      {state.kind === "loaded" && (
        <div className="min-h-0 flex-1 overflow-y-auto lg:overflow-hidden">
          <SimulationWorkbench sim={state.sim} selfPath={selfPath}
            headerEnd={<span className="text-xs text-muted-foreground">Read-only link</span>} />
        </div>
      )}
    </div>
  );
}
