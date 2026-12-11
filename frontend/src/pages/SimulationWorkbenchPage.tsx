import { useCallback, useEffect, useState } from "react";
import { Link, useParams } from "react-router-dom";

import { fetchSimulation, simulationPath, type Simulation } from "@/api/simulations";
import { ErrorState, LoadingSpinner } from "@/components/opps/LoadingStates";
import { ShareControl } from "@/components/simulation/ShareControl";
import { SimulationWorkbench } from "@/components/simulation/SimulationWorkbench";

type LoadState =
  | { kind: "loading" }
  | { kind: "error"; message: string }
  | { kind: "loaded"; sim: Simulation };

/**
 * A simulation inside the opp workbench: `/w/<ws>/opps/<opp>/simulations/<id>`.
 * Spec: docs/specs/2026-12-08-time-based-simulation-design.md § Viewing.
 * The workbench itself is `SimulationWorkbench`; this page loads the members'
 * payload and adds the members' header pieces (opp link, Share, All simulations).
 */
export default function SimulationWorkbenchPage() {
  const { workspaceSlug = "", slug = "", simId = "" } = useParams();
  const [state, setState] = useState<LoadState>({ kind: "loading" });
  const [shareUrl, setShareUrl] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    setState({ kind: "loading" });
    fetchSimulation(workspaceSlug, simId, slug)
      .then((sim) => {
        if (cancelled) return;
        setState({ kind: "loaded", sim });
        setShareUrl(sim.share_url ?? null);
      })
      .catch((e: unknown) =>
        !cancelled && setState({ kind: "error", message: e instanceof Error ? e.message : String(e) }));
    return () => { cancelled = true; };
  }, [workspaceSlug, simId, slug]);

  const selfPath = useCallback(
    (at: { frame: number; panel: string | null }) => simulationPath(workspaceSlug, slug, simId, at),
    [workspaceSlug, slug, simId]);

  if (state.kind === "loading") return <LoadingSpinner label="Loading the simulation…" />;
  if (state.kind === "error") return <ErrorState message={state.message} />;
  const { sim } = state;
  const oppHref = `/w/${workspaceSlug}/opps/${encodeURIComponent(sim.opp)}`;

  return (
    <SimulationWorkbench
      sim={sim}
      selfPath={selfPath}
      oppLink={(name) => <Link to={oppHref} className="min-w-0 hover:underline">{name}</Link>}
      headerEnd={
        <>
          {sim.can_share && (
            <ShareControl workspaceSlug={workspaceSlug} simId={simId} opp={sim.opp}
              url={shareUrl} onChange={setShareUrl} />
          )}
          <Link to={`/w/${workspaceSlug}/simulations`}
            className="text-xs text-muted-foreground hover:text-foreground hover:underline">
            All simulations
          </Link>
        </>
      }
    />
  );
}
