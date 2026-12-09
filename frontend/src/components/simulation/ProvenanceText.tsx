import type { SimulationPanel } from "@/api/simulations";

import { ProvenanceBadge } from "./ProvenanceBadge";

/**
 * Where a panel came from, in words: "Real Labs page · simulated data (ACE generated the
 * firm responses)". A simulation written before panels carried a `source` falls back to
 * the old real / synthetic / simulated badge.
 */
export function ProvenanceText({ panel, className }: { panel: SimulationPanel; className?: string }) {
  if (panel.source) {
    return (
      <p className={className ?? "break-words text-xs text-muted-foreground"} data-testid="sim-source">
        {panel.source}
      </p>
    );
  }
  return <ProvenanceBadge value={panel.provenance} />;
}
