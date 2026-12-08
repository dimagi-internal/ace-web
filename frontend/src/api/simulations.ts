/**
 * Time-based simulations API client.
 *
 * GET /api/w/{ws}/simulations                  list
 * GET /api/w/{ws}/simulations/{sim_id}         simulation + frames + events
 *
 * Server responses are `response={200: dict}` (the panel shape is read from
 * Drive YAML), so the generated types carry no body; hand-typed here.
 *
 * Spec: docs/specs/2026-12-08-time-based-simulation-design.md
 */
import { apiClient } from "./apiClient";

/** Where a panel's content came from. `unlabelled` is the server's word for
 *  a panel whose producer gave no (or an unknown) label — shown loudly, never
 *  promoted to `real`. */
export type Provenance = "real" | "synthetic" | "simulated" | "unlabelled";

export interface SimulationLink {
  readonly label: string;
  readonly url: string;
}

export interface SimulationPanel {
  readonly surface: string;
  readonly title: string;
  readonly provenance: Provenance;
  readonly provenance_note: string;
  readonly image_url: string | null;
  readonly phone_image_url: string | null;
  readonly data_url: string | null;
  readonly links: readonly SimulationLink[];
  readonly caption: string;
  readonly captured_at: string;
  readonly capture_note: string;
  readonly highlights: readonly string[];
}

export interface SimulationFrame {
  readonly index: number;
  readonly dir: string;
  readonly as_of: string;
  readonly as_of_label: string;
  readonly day: number | null;
  readonly label: string;
  readonly summary: string;
  readonly panels: readonly SimulationPanel[];
  readonly missing: boolean;
  readonly event_seqs: readonly number[];
}

export interface SimulationEvent {
  readonly seq: number;
  readonly at: string;
  readonly at_label: string;
  readonly day: number | null;
  readonly surface: string;
  readonly text: string;
  readonly provenance: Provenance;
  readonly frame_index: number | null;
}

export interface SimulationSummary {
  readonly id: string;
  readonly opp: string;
  readonly title: string;
  readonly summary: string;
  readonly period: { readonly start: string; readonly weeks: number | null };
  readonly surfaces: readonly string[];
  readonly frame_count: number;
  readonly updated_at: string | null;
}

export interface Simulation extends SimulationSummary {
  readonly frames: readonly SimulationFrame[];
  readonly events: readonly SimulationEvent[];
  readonly period_days: number;
}

export async function listSimulations(workspaceSlug: string): Promise<SimulationSummary[]> {
  const { data, response } = await apiClient.GET("/api/w/{workspace_slug}/simulations", {
    params: { path: { workspace_slug: workspaceSlug } },
  });
  if (!response.ok) throw new Error(`Couldn't load simulations (${response.status}).`);
  return ((data as unknown as { simulations?: SimulationSummary[] })?.simulations ?? []).slice();
}

export async function fetchSimulation(
  workspaceSlug: string,
  simId: string,
  opp?: string | null,
): Promise<Simulation> {
  const { data, response } = await apiClient.GET("/api/w/{workspace_slug}/simulations/{sim_id}", {
    params: {
      path: { workspace_slug: workspaceSlug, sim_id: simId },
      query: opp ? { opp } : {},
    },
  });
  if (response.status === 404) throw new Error("This simulation doesn't exist in this workspace.");
  if (!response.ok) throw new Error(`Couldn't load this simulation (${response.status}).`);
  return data as unknown as Simulation;
}
