import { useEffect, useState } from "react";
import { Navigate, useParams, useSearchParams } from "react-router-dom";

import { fetchSimulation, simulationPath } from "@/api/simulations";
import { ErrorState, LoadingSpinner } from "@/components/opps/LoadingStates";

/**
 * The retired standalone viewer's address, `/w/<ws>/simulations/<id>`:
 * resolves the simulation's opp from the API payload and replaces the URL
 * with the workbench view, `/w/<ws>/opps/<opp>/simulations/<id>`, keeping
 * `?frame=` (and `?panel=`, or the old viewer's `?follow=`).
 */
export default function SimulationRedirectPage() {
  const { workspaceSlug = "", simId = "" } = useParams();
  const [params] = useSearchParams();
  const opp = params.get("opp");
  const [state, setState] = useState<{ to: string } | { error: string } | null>(null);

  useEffect(() => {
    let cancelled = false;
    fetchSimulation(workspaceSlug, simId, opp)
      .then((sim) => {
        if (cancelled) return;
        const frame = params.get("frame");
        const panel = params.get("panel") ?? params.get("follow");
        setState({
          to: simulationPath(workspaceSlug, sim.opp, sim.id, {
            frame: frame !== null && frame !== "" && Number.isFinite(Number(frame)) ? Number(frame) : undefined,
            panel,
          }),
        });
      })
      .catch((e: unknown) => !cancelled && setState({ error: e instanceof Error ? e.message : String(e) }));
    return () => { cancelled = true; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [workspaceSlug, simId, opp]);

  if (state === null) return <LoadingSpinner label="Opening the simulation…" />;
  if ("error" in state) return <ErrorState message={state.error} />;
  return <Navigate to={state.to} replace />;
}
