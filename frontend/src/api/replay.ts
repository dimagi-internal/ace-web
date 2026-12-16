/**
 * Run replay API client.
 *
 * GET /api/w/{workspace_slug}/opps/{slug}/runs/{run_id}/replay
 *
 * The response is `response={200: dict}` server-side (it nests the legacy
 * serialize_opp_* step/judge/decision shapes, which a thin Pydantic schema
 * would silently drop fields from), so the generated types carry no body and
 * we hand-type it here.
 *
 * See docs/architecture/opp-runs-replay.md § Run replay.
 */
import { apiClient } from "./apiClient";
import type { ProductPreview, RunProduct } from "./types.ws";

/** How a run's clock was established.
 *
 * - `measured` — steps carry their own timestamps. Step times are real.
 * - `phase`    — only phase boundaries are stamped (what a real run actually
 *   records). The run clock and the per-phase ledger are real; step offsets
 *   are interpolated for layout and carry `t_estimated`, so the player must
 *   not print them as step times.
 * - `ordinal`  — nothing is stamped. Sequence only, no clock anywhere.
 */
export type TimingSource = "measured" | "phase" | "ordinal";

/** One act today — the step-through timeline. */
export type ReplayActId = "timeline";

export interface DemoArtifact {
  readonly name: string | null;
  readonly url: string | null;
}

export interface DemoJudge {
  readonly score?: number | null;
  /** Server-normalised 0-100. The Workbench prefers this over `score`. */
  readonly score_pct?: number | null;
  readonly passed?: boolean | null;
  readonly rationale?: string | null;
  readonly criteria?: Record<string, unknown> | null;
}

export interface DemoQaResult {
  readonly verdict?: string | null;
  readonly passed?: boolean | null;
  readonly failures?: readonly unknown[] | null;
  readonly checks_run?: number | null;
  readonly checks_failed?: number | null;
}

export interface DemoEvent {
  readonly seq: number;
  /** Seconds from the run origin, or null when nothing places this event. */
  readonly t: number | null;
  /** True when `t` was interpolated across the phase for layout rather than
   *  measured. Never render an estimated `t` as a time. */
  readonly t_estimated?: boolean;
  readonly kind: "phase_start" | "step_start" | "step_end";
  readonly phase: string;
  readonly phase_display: string;
  readonly skill?: string | null;
  readonly skill_display?: string | null;
  readonly status?: string | null;
  readonly preview_text?: string | null;
  readonly duration_seconds?: number | null;
  readonly artifacts?: readonly DemoArtifact[];
  readonly judge?: DemoJudge | null;
  readonly qa_result?: DemoQaResult | null;
  readonly error?: string | null;
}

/** One skill in the run's plan, ran or not. */
export interface LadderStep {
  readonly skill: string;
  readonly skill_display: string;
  readonly ordinal: number | null;
  readonly status: string | null;
  /** False for a step that never ran — shown greyed so the audience can see
   *  what was still ahead, rather than steps appearing from nowhere. */
  readonly ran: boolean;
  readonly has_judge?: boolean | null;
  readonly judge: DemoJudge | null;
  readonly qa_result: DemoQaResult | null;
  readonly preview_text?: string | null;
  readonly error?: string | null;
  readonly artifacts: readonly DemoArtifact[];
}

export interface LadderPhase {
  readonly phase: string;
  readonly phase_display: string;
  readonly ordinal: number | null;
  readonly steps: readonly LadderStep[];
}

/** A screenshot plus the beat it was taken at. */
export interface ReplayPreview extends ProductPreview {
  /** The step_end of the skill that CAPTURED it (never before its product).
   *  Null when no beat in this run places it (shown at the final beat). */
  readonly reveal_seq: number | null;
}

/** A product plus the beat that made it. */
export interface ReplayProduct extends RunProduct {
  /** Index into `events` of the beat that brought it into being — its
   *  producer's step_end, else its phase's last step_end. Null when no beat
   *  in this run places it (shown at the final beat). */
  readonly reveal_seq: number | null;
  previews?: ReplayPreview[];
}

export interface FlowInput {
  readonly path: string;
  readonly description: string;
  /** Producing skill, `"external"` for a human-provided input, or null. */
  readonly producer: string | null;
  readonly producer_phase: string | null;
}

export interface FlowOutput {
  readonly path: string;
  readonly description: string;
  readonly consumers: readonly { readonly skill: string; readonly phase: string | null }[];
}

/** What a skill DECLARES it takes in and hands on, per the plugin's artifact
 *  manifest — the plan, not a trace of this run's reads. */
export interface SkillFlow {
  readonly inputs: readonly FlowInput[];
  readonly outputs: readonly FlowOutput[];
}

export interface DemoTimeline {
  readonly timing_source: TimingSource;
  readonly origin: string | null;
  readonly wall_seconds: number | null;
  readonly events: readonly DemoEvent[];
  /** The run's whole plan, phase by phase. */
  readonly ladder: readonly LadderPhase[];
  /** What the run built, each with the beat it appears at (schema v2). */
  readonly products?: readonly ReplayProduct[];
  /** Per skill: what it took in and handed on (schema v2). */
  readonly flow?: Readonly<Record<string, SkillFlow>>;
}

export type ReplayActData = DemoTimeline;

export interface ReplayAct {
  readonly id: ReplayActId;
  readonly title: string;
  readonly available: boolean;
  /** Present whenever `available` is false — the player says why rather than
   *  rendering an empty act. */
  readonly unavailable_reason: string | null;
  readonly data: ReplayActData;
}

export interface DemoRunHeader {
  readonly opp_slug: string | null;
  readonly opp_title: string | null;
  readonly run_id: string | null;
  readonly status: string | null;
  readonly started_at: string | null;
  readonly completed_at: string | null;
  readonly wall_seconds: number | null;
  readonly step_count: number;
}

export interface ReplayPayload {
  readonly schema_version: number;
  readonly run: DemoRunHeader;
  readonly timing_source: TimingSource;
  readonly capabilities: Readonly<Record<ReplayActId, boolean>>;
  readonly acts: readonly ReplayAct[];
}

export async function fetchReplay(
  workspaceSlug: string,
  slug: string,
  runId: string,
): Promise<ReplayPayload> {
  const { data, response } = await apiClient.GET(
    "/api/w/{workspace_slug}/opps/{slug}/runs/{run_id}/replay",
    {
      params: {
        path: { workspace_slug: workspaceSlug, slug, run_id: runId },
      },
    },
  );
  if (!response.ok) {
    throw new Error(`Couldn't load this run (${response.status}).`);
  }
  return data as unknown as ReplayPayload;
}

/** Pull one act out of a payload, typed. Returns null when the run can't
 *  support it — callers render the reason, not an empty stage. */
export function actOf(payload: ReplayPayload, id: ReplayActId): ReplayAct | null {
  return payload.acts.find((a) => a.id === id) ?? null;
}

/** The timeline act's data, or null when this run can't be replayed. */
export function timelineOf(payload: ReplayPayload): DemoTimeline | null {
  const act = actOf(payload, "timeline");
  return act?.available ? (act.data as DemoTimeline) : null;
}

/** `GET …/runs/{run_id}/flow` — what each step declares it takes in and hands
 *  on, without the replay's beat stream. The Phases screen's rail shows it on
 *  every visit. */
export async function fetchRunFlow(
  workspaceSlug: string,
  slug: string,
  runId: string,
): Promise<Readonly<Record<string, SkillFlow>>> {
  const { data, response } = await apiClient.GET(
    "/api/w/{workspace_slug}/opps/{slug}/runs/{run_id}/flow",
    { params: { path: { workspace_slug: workspaceSlug, slug, run_id: runId } } },
  );
  if (!response.ok) throw new Error(`Couldn't load this run's flow (${response.status}).`);
  const body = data as unknown as { flow?: Record<string, SkillFlow> };
  return body.flow ?? {};
}
