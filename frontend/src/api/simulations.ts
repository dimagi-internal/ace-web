/**
 * Time-based simulations API client.
 *
 * GET /api/w/{ws}/simulations[?opp=<slug>]    list (all, or one opp's)
 * GET /api/w/{ws}/simulations/{sim_id}         simulation + frames + events
 * POST/DELETE /api/w/{ws}/simulations/{sim_id}/share   create / turn off the read-only link
 * GET /api/opps/public/simulations/{token}      a shared simulation (no auth)
 *
 * Schema v2 fields (links registry, frame taken_at/numbers/changes, panel
 * snapshot + labelled links) are optional: a v1 simulation reads with them
 * null / empty, and the viewer says "not recorded" rather than guessing.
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

/** How ACE's link checker last found a link to open: `ok`, `needs_access`
 *  (the reader needs a grant), `login_required`, `not_found`, `forbidden`,
 *  `wrong_page` (it opened on a known empty-state/error page), `http_<n>`,
 *  `error`. Other strings are shown as given. */
export type LinkStatus =
  | "ok" | "needs_access" | "login_required" | "not_found" | "forbidden" | "wrong_page" | "error"
  | (string & {});

/** Where a panel's screen was shown when it was captured: the Connect app on a
 *  phone or emulator, or a web page in a browser (Connect Web at phone width
 *  is still a browser). */
export type ShownOn = "device" | "browser";

export interface SimulationLink {
  readonly label: string;
  readonly url: string;
  /** v1 links carry none: the server reports `unlabelled`. */
  readonly provenance: Provenance;
  readonly access: string | null;
  readonly status: LinkStatus | null;
  readonly note: string | null;
  readonly checked_at: string | null;
  /** A short tag shown only when the reader can NOT open it ("needs an HQ login"); else null. */
  readonly blocked?: string | null;
}

/** One entry in simulation.yaml's `links` registry. */
export interface SimulationRegistryLink extends SimulationLink {
  readonly group: string | null;
}

/** A panel's frozen snapshot. The only kind is `workflow_run`: a Labs
 *  workflow saved run (the workflow page opened with `?run=<id>`). Panels for
 *  the call, Connect, apps and phones have none; they are shown live. */
export interface SimulationSnapshot {
  readonly url: string | null;
  readonly kind: "workflow_run";
  readonly label: string | null;
  readonly taken_at: string | null;
}

export interface SimulationNumber {
  readonly label: string;
  /** null = the producer named the number but recorded no value. */
  readonly value: string | null;
}

export interface SimulationChange {
  readonly surface: string;
  readonly text: string;
  readonly provenance: Provenance;
}

export interface SimulationPanel {
  readonly surface: string;
  readonly title: string;
  readonly provenance: Provenance;
  readonly provenance_note: string;
  /** Provenance in words ("Real Labs page · simulated data (…)"); "" on older simulations. */
  readonly source?: string;
  readonly image_url: string | null;
  readonly phone_image_url: string | null;
  readonly data_url: string | null;
  readonly links: readonly SimulationLink[];
  readonly snapshot: SimulationSnapshot | null;
  readonly caption: string;
  /** Real time the screen was captured ("" when not recorded). */
  readonly captured_at: string;
  readonly capture_note: string;
  readonly highlights: readonly string[];
  /** Where the screen was shown; null when not recorded. */
  readonly shown_on?: ShownOn | null;
  /** What the screen is, in a few words ("Connect Web", "Labs report"). */
  readonly screen?: string | null;
  /** The account it was captured as ("ACE Test 5 (test worker)"). */
  readonly signed_in_as?: string | null;
  /** Who played which side ("ACE played the worker's side; …"). */
  readonly played_by?: string | null;
}

export interface SimulationManageLink {
  readonly label: string;
  readonly url: string;
  /** Who can open it ("Members of ACE's Connect org (Jon: admin)"). */
  readonly access: string;
  /** A short tag shown only when the reader can NOT open it; else null. */
  readonly blocked?: string | null;
  /** How the link checker last found it to open; null/absent when not checked. */
  readonly status?: LinkStatus | null;
  readonly checked_at?: string | null;
}

/** A download's first rows, shown instead of a screenshot. */
export interface SimulationPreview {
  readonly columns: readonly string[];
  readonly rows: readonly (readonly string[])[];
  readonly total_rows: number;
  readonly note: string;
}

/** A page a reviewer might click into from the step, captured when the simulation reached it. */
export interface SimulationGalleryItem {
  readonly title: string;
  /** The live page or download; null when there is none to open. */
  readonly url: string | null;
  readonly kind: "page" | "csv";
  readonly image_url: string | null;
  readonly preview: SimulationPreview | null;
  readonly note: string;
  readonly blocked: string | null;
  /** How the link checker last found `url` to open; null/absent when not checked. */
  readonly status?: LinkStatus | null;
  readonly checked_at?: string | null;
}

export interface SimulationFrame {
  readonly index: number;
  readonly dir: string;
  readonly as_of: string;
  readonly as_of_label: string;
  readonly day: number | null;
  readonly label: string;
  readonly summary: string;
  /** What genuinely ran through a real system at this step, in one line; "" when nothing did. */
  readonly ran_for_real?: string;
  /** Where a person does or watches this step's work (Connect's work-area, assignment and visits
   * pages; the Labs monitor run). */
  readonly manage_links?: readonly SimulationManageLink[];
  /** Every page a reviewer might click into from the step, each captured at the step. */
  readonly gallery?: readonly SimulationGalleryItem[];
  /** Real time the frame was frozen (v2), or null. */
  readonly taken_at: string | null;
  readonly numbers: readonly SimulationNumber[];
  readonly changes: readonly SimulationChange[];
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
  /** An explicit `frame: <dir>` pin from simulation.yaml ("" when unpinned). */
  readonly frame: string;
  readonly frame_index: number | null;
}

export interface SimulationSummary {
  readonly id: string;
  readonly opp: string;
  readonly title: string;
  readonly summary: string;
  /** One line saying the whole thing is a simulation; "" on older simulations. */
  readonly banner?: string;
  readonly period: { readonly start: string; readonly weeks: number | null };
  readonly surfaces: readonly string[];
  readonly frame_count: number;
  readonly updated_at: string | null;
}

export interface Simulation extends SimulationSummary {
  /** From the opp's ace-web row; null when it has none. */
  readonly opp_display_name: string | null;
  readonly links: readonly SimulationRegistryLink[];
  readonly frames: readonly SimulationFrame[];
  readonly events: readonly SimulationEvent[];
  readonly period_days: number;
  /** The read-only share link, when a member has created one (members' view only). */
  readonly share_url?: string | null;
  /** The reader may create / turn off the share link (members' view only). */
  readonly can_share?: boolean;
  /** True on the payload a share link serves. */
  readonly shared?: boolean;
}

export async function listSimulations(
  workspaceSlug: string,
  opp?: string | null,
): Promise<SimulationSummary[]> {
  const { data, response } = await apiClient.GET("/api/w/{workspace_slug}/simulations", {
    params: { path: { workspace_slug: workspaceSlug }, query: opp ? { opp } : {} },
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
  return normalizeSimulation(data as unknown as Simulation);
}

/** A simulation shared with a read-only link: no sign-in. */
export async function fetchPublicSimulation(token: string): Promise<Simulation> {
  const base = (import.meta.env.BASE_URL ?? "/").replace(/\/$/, "");
  const resp = await fetch(`${base}/api/opps/public/simulations/${encodeURIComponent(token)}`);
  if (resp.status === 404) {
    throw new Error("This link doesn't open a simulation. It may have been turned off.");
  }
  if (!resp.ok) throw new Error(`Couldn't load this simulation (${resp.status}).`);
  return normalizeSimulation((await resp.json()) as Simulation);
}

/** Create (or get back) the simulation's read-only link. */
export async function createShareLink(
  workspaceSlug: string, simId: string, opp: string,
): Promise<string> {
  const { data, response } = await apiClient.POST("/api/w/{workspace_slug}/simulations/{sim_id}/share", {
    params: { path: { workspace_slug: workspaceSlug, sim_id: simId }, query: { opp } },
  });
  if (!response.ok) throw new Error(`Couldn't create the link (${response.status}).`);
  return (data as unknown as { url: string }).url;
}

/** Turn the read-only link off: it stops opening at once. */
export async function revokeShareLink(workspaceSlug: string, simId: string, opp: string): Promise<void> {
  const { response } = await apiClient.DELETE("/api/w/{workspace_slug}/simulations/{sim_id}/share", {
    params: { path: { workspace_slug: workspaceSlug, sim_id: simId }, query: { opp } },
  });
  if (!response.ok) throw new Error(`Couldn't turn the link off (${response.status}).`);
}

/** Fill the schema-v2 keys an older server (or a cached payload) omits with
 *  their "absent" values — null or empty, never a guessed value — so the
 *  viewer only ever deals with one shape. */
export function normalizeSimulation(raw: Simulation): Simulation {
  const link = <L extends SimulationLink>(l: L): L => ({
    ...l,
    provenance: l.provenance ?? "unlabelled",
    access: l.access ?? null,
    status: l.status ?? null,
    note: l.note ?? null,
    checked_at: l.checked_at ?? null,
  });
  return {
    ...raw,
    opp_display_name: raw.opp_display_name ?? null,
    links: (raw.links ?? []).map((l) => ({ ...link(l), group: l.group ?? null })),
    events: (raw.events ?? []).map((e) => ({ ...e, frame: e.frame ?? "" })),
    frames: (raw.frames ?? []).map((f) => ({
      ...f,
      taken_at: f.taken_at ?? null,
      numbers: f.numbers ?? [],
      changes: f.changes ?? [],
      panels: (f.panels ?? []).map((p) => ({
        ...p,
        links: (p.links ?? []).map(link),
        snapshot: p.snapshot ?? null,
      })),
    })),
  };
}

/** The workbench address of a simulation (and optionally a frame / panel).
 *  Relative to the router basename (`/ace`). */
export function simulationPath(
  workspaceSlug: string,
  opp: string,
  simId: string,
  at?: { frame?: number; panel?: string | null },
): string {
  const base = `/w/${workspaceSlug}/opps/${encodeURIComponent(opp)}/simulations/${encodeURIComponent(simId)}`;
  const q = new URLSearchParams();
  if (at?.frame !== undefined) q.set("frame", String(at.frame));
  if (at?.panel) q.set("panel", at.panel);
  const qs = q.toString();
  return qs ? `${base}?${qs}` : base;
}
