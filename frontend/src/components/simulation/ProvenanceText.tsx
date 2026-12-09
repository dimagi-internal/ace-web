import type { SimulationPanel } from "@/api/simulations";

/**
 * The one provenance line a panel may carry: a plain sentence for a step that really ran
 * through a live system ("Ran for real on 5 Dec: …"). Everything in a simulation is
 * simulated, so there is no tag or badge for that (Jon, 2026-12-09: "the tag doesn't make
 * sense to me, lets remove it"); a panel with no `source` shows nothing.
 */
export function ProvenanceText({ panel, className }: { panel: SimulationPanel; className?: string }) {
  if (!panel.source) return null;
  return (
    <p className={className ?? "break-words text-xs text-muted-foreground"} data-testid="sim-source">
      {panel.source}
    </p>
  );
}
