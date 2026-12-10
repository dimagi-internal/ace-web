/**
 * types.ws.ts — WebSocket protocol types and session detail shapes.
 *
 * These types describe the Channels WebSocket protocol (WsAction / WsEvent)
 * and the server-side session+message shapes that aren't captured as Pydantic
 * response bodies in the v2 OpenAPI schema (session detail, messages, etc.).
 *
 * All resource-layer types that ARE in generated.ts (WorkspaceOut, OppCardOut,
 * PersonalTokenOut, etc.) should be imported from generated.ts instead.
 */

import type { RunExecution } from "@/canopy/runState";

// ---------------------------------------------------------------------------
// Core enum aliases — exported for backward compat with consumer files
// ---------------------------------------------------------------------------

export type SessionStatus = "active" | "archived" | "imported";
export type BackendKind = "cli" | "api" | "mcp";
export type SessionSource = "web" | "upload";
export type MessageStatus = "pending" | "streaming" | "complete" | "error";
export type MessageRole =
  | "user"
  | "assistant"
  | "system"
  | "tool_use"
  | "tool_result";

// ---------------------------------------------------------------------------
// Session + message shapes (v2 endpoints return these but schema is opaque)
// ---------------------------------------------------------------------------

export interface Session {
  slug: string;
  title: string;
  status: SessionStatus;
  backend_kind: BackendKind;
  source: SessionSource;
  cli_session_id: string | null;
  created_at: string;
  updated_at: string;
  message_count: number;
  preview: string;
  opp_slug: string;
  opp_run_id: string;
  opp_step_skill: string;
  opp_display_name: string;
  opp_step_skill_display: string;
}

export interface SessionDetail extends Session {
  messages: Message[];
}

export interface SessionListPage {
  items: Session[];
  total: number;
  // Legacy DRF pagination fields (used by the non-workspace path in sessions.ts).
  page: number;
  page_size: number;
  // v2 pagination fields (present when workspace-scoped path is used).
  offset?: number;
  limit?: number;
}

export interface Message {
  id: number;
  turn_index: number;
  role: MessageRole;
  content: Record<string, unknown>;
  plaintext: string;
  status: MessageStatus;
  error_detail: string | null;
  started_at: string | null;
  completed_at: string | null;
  created_at: string;
}

export interface Draft {
  id: number;
  slot: "next" | "queued";
  status: "open" | "sent" | "discarded";
  body: string;
  version: number;
  last_editor: number;
  last_edit_at: string;
}

export interface Participant {
  user_id: number;
  email: string;
  display_name: string;
  role: "owner" | "editor" | "viewer";
  joined_at: string;
  last_seen_at: string | null;
}

export interface SessionState {
  messages: Message[];
  active_draft: Draft | null;
  participants: Participant[];
  presence_user_ids: number[];
  current_user_id: number;
}

// ---------------------------------------------------------------------------
// WebSocket protocol
// ---------------------------------------------------------------------------

export type WsAction =
  | { action: "chat.send"; data: Record<string, never> }
  | { action: "chat.stop"; data: { message_id: number } }
  | { action: "draft.update"; data: { version: number; body: string } }
  | { action: "draft.take_over"; data: Record<string, never> }
  | { action: "draft.discard"; data: Record<string, never> }
  | { action: "presence.heartbeat"; data: Record<string, never> };

export type WsEvent =
  | { event: "session.state"; data: SessionState }
  | { event: "session.error"; data: { code: string; message: string; detail?: unknown } }
  | { event: "session.title_updated"; data: { title: string } }
  | { event: "chat.stream_start"; data: { message_id: number; turn_index: number } }
  | { event: "chat.delta"; data: { message_id: number; text: string } }
  | { event: "chat.tool_use"; data: { parent_message_id: number; tool_message_id: number; block: Record<string, unknown> } }
  | { event: "chat.tool_result"; data: { parent_message_id: number; tool_message_id: number; block: Record<string, unknown> } }
  | { event: "chat.stream_complete"; data: { message_id: number; plaintext: string } }
  | { event: "chat.stream_error"; data: { message_id: number; detail: string } }
  | { event: "chat.stream_cancelled"; data: { message_id: number; partial_len: number } }
  | { event: "draft.updated"; data: Draft }
  | { event: "draft.lock_changed"; data: { draft_id: number; holder_user_id: number | null; expires_at: number | null } }
  | { event: "draft.committed"; data: { draft_id: number; message_id: number; user_message_id: number } }
  | { event: "draft.discarded"; data: { draft_id: number } }
  | { event: "presence.joined"; data: { user_id: number; email: string; display_name: string } }
  | { event: "presence.left"; data: { user_id: number } };

// ---------------------------------------------------------------------------
// Legacy envelope (used by client.ts DRF path; not emitted by v2 endpoints)
// ---------------------------------------------------------------------------

export interface ApiEnvelope<T> {
  data: T | null;
  error: { code: string; message: string } | null;
}

// ---------------------------------------------------------------------------
// Share token shapes (v2 endpoint has opaque response)
// ---------------------------------------------------------------------------

export interface ShareTokenInfo {
  token: string;
  url: string;
  created_at: string;
}

export interface ShareTokenListItem {
  token: string;
  created_at: string;
  revoked_at: string | null;
}

export interface SharedSession {
  title: string;
  messages: SharedMessage[];
}

export interface SharedMessage {
  turn_index: number;
  role: MessageRole;
  content: Record<string, unknown>;
  plaintext: string;
  status: MessageStatus;
  created_at: string;
}

// ---------------------------------------------------------------------------
// CLI auth shapes (v2 schema uses opaque dict for user/global sub-objects)
// ---------------------------------------------------------------------------

export interface CliAuthStatus {
  authenticated: boolean;
  user: { has_blob: boolean; token_prefix: string | null };
  global: { has_blob: boolean };
}

export interface CliAuthPromoteResult {
  promoted: boolean;
  token_prefix: string;
}

export interface NovaAuthStatus {
  connected: boolean;
  valid: boolean;
  expires_at: number | null;
  scope: string | null;
  can_manage: boolean;
}

// ---------------------------------------------------------------------------
// Opp workbench types (v2 OppSnapshot endpoint has opaque response)
// ---------------------------------------------------------------------------

export interface OppCard {
  slug: string;
  display_name: string;
  labels: string[];
  tags: string[];
  created_at: string | null;
  created_by: string | null;
  current_run_id: string | null;
  current_phase: string | null;
  current_phase_display: string | null;
  current_step: string | null;
  current_step_display: string | null;
  status: string;
  eval_score: number | null;
  eval_score_pct: number | null;
  eval_passed: boolean | null;
  last_activity_at: string | null;
  run_count: number;
  // Per-run summary populated by the workspace /opps list endpoint so the
  // OppCardRunsStrip can render phase-chip data without per-card fan-out.
  // Newest-first; empty for flat-layout opps with no runs/ subfolder.
  // See #512 — this replaced N parallel /opps/{slug}/runs calls.
  runs_summary: RunSummary[];
}

export interface Artifact {
  name: string;
  drive_file_id: string;
  drive_web_link: string;
  mime_type: string;
  size_bytes: number | null;
  path: string;
}

export type JudgeCriterionValue =
  | number
  | { score?: number; weight?: number; strength?: string; weakness?: string; [k: string]: unknown };

export interface Judge {
  score: number | null;
  score_pct: number | null;
  passed: boolean | null;
  evaluated_at: string | null;
  criteria: Record<string, JudgeCriterionValue>;
  rationale: string;
}

export interface QAFailure {
  check: string;
  type: string;
  detail: string;
  auto_fix_hint: string;
}

export interface QAResult {
  skill: string;
  target_skill: string;
  verdict: "pass" | "fail" | "incomplete";
  ran_at: string | null;
  capture_path: string | null;
  stats: { checks_run: number; checks_passed: number; checks_failed: number };
  failures: QAFailure[];
  auto_fix: { attempted: boolean | null; attempts: number | null; succeeded: boolean | null } | null;
}

export interface Step {
  skill_name: string;
  display_name: string;
  phase: string;
  phase_display: string;
  ordinal: number;
  status: string;
  started_at: string | null;
  completed_at: string | null;
  error: string | null;
  has_judge: boolean;
  is_recurring: boolean;
  preview_text: string;
  judge: Judge | null;
  qa_result: QAResult | null;
  /** The plugin's recorded QA decision for this producer
   *  (skills/_qa-decisions.md). Absent on older snapshots / unknown skills. */
  qa_policy?: QaPolicy | null;
  artifacts: Artifact[];
}

export interface QaPolicy {
  /** standalone: its own `<skill>-qa` · inline: the step checks itself as it
   *  works · none: no QA by design · is_qa: this step IS a QA skill. */
  status: "standalone" | "inline" | "none" | "is_qa" | "pending" | "not_applicable";
  /** The registry's own wording, e.g. "inline QA". */
  label: string;
  /** Why — the registry's first sentence or two. */
  reason: string;
}

export interface PhaseInfo {
  name: string;
  display_name: string;
  ordinal: number;
  agent: string;
}

export interface Decision {
  id: string;
  phase: string;
  phase_raw: string;
  skill: string;
  question: string;
  ai_default: string;
  override: string;
  options_considered: string[];
  source: string;
  /**
   * `human-decided` — a person ruled on it outright; `deferred` — not needed
   * for this pilot, revisit when `revisit_when` (ACE spec 2026-10-04).
   */
  status: "ai-default" | "overridden" | "human-decided" | "deferred";
  /** AI's rationale for the ai-default pick (read from YAML `reasoning`). */
  notes: string;
  /** Human's rationale when status=overridden (read from YAML `override_reasoning`). */
  override_reasoning: string;
  /**
   * v4 (ACE PRs #554/#555/#556). How the AI grounded its default:
   * `stated` (directly in the source), `inferred` (extrapolated beyond it),
   * or `conflicting` (resolves disagreeing source signals). Legacy v3 logs
   * default to `stated` server-side.
   */
  evidence_basis: "stated" | "inferred" | "conflicting";
  /**
   * Competing source readings — populated (≥2) only when
   * `evidence_basis === "conflicting"`. Each entry is one source signal that
   * disagreed with the others.
   */
  conflict_signals: string[];
  /**
   * Set when this row is HISTORY: the id of the row that replaced it — a
   * later row that corrected it in-run (ace#1421), or the live row a fork
   * re-runs after retiring this one under a renamed id (ace#2582). A
   * superseded row is never a live choice; see `splitSuperseded`. Absent or
   * "" on a live row (and on snapshots cached before the field existed).
   */
  superseded_by?: string;
  // ── Optional review fields (ACE, 2026-10). Absent on older runs and on
  // snapshots cached before they existed; "" means "not set". Every
  // consumer must render sensibly without them.
  /** `recommended-confirmation` puts the row in "Recommended to confirm before launch". */
  review_ask?: string;
  /** One plain sentence: why a reviewer should confirm this before launch. */
  confirm_reason?: string;
  /** One-line plain-language summary of the choice. */
  plain?: string;
  /** Partner-facing wording of `question` — the row's headline when present. */
  plain_question?: string;
  /** Display form of the AI default (e.g. "7,500 MWK"); `ai_default` stays the exact option. */
  plain_value?: string;
  /** Where a reviewer can check the choice landed (a screen, a form…). */
  check_at?: string;
  /** What "right" looks like when they check. */
  correct_looks_like?: string;
  /** `partner` | `internal`; absent = partner. Internal rows are hidden by default. */
  audience?: string;
  /** Rule rows: `record` | `entity` | `worker` | `programme`. */
  scope?: string;
  /** Rule rows: `enforced` | `by-design` | `gap`. */
  enforcement?: string;
  // ── The ask fields (ACE spec 2026-10-04, open questions into decisions).
  /** Who must answer: `partner` | `implementing-org` | `dimagi` | free text. */
  owner?: string;
  /** With `review_ask: required-before`: `award` | `go-live` | `closeout` | `extension`. */
  needed_by?: string;
  /** Where the answer arrives: `review` | `solicitation:<question-id>` | `call`. */
  answer_channel?: string;
  /** On a `deferred` row: when to look at it again, in one plain sentence. */
  revisit_when?: string;
  /** The run this row was carried in from (a fork or clone). */
  inherited_from_run?: string;
}

export interface Run {
  run_id: string;
  mode: "auto" | "review" | "dry-run" | "sandbox";
  status: "running" | "blocked" | "complete" | "failed" | "abandoned";
  started_at: string | null;
  completed_at: string | null;
  current_phase: string | null;
  current_step: string | null;
  skill_versions: Record<string, string>;
  notes: string;
  steps: Step[];
  decisions: Decision[];
  /** What the run built — its `phases.<phase>.products.*` handoffs,
   *  flattened server-side by apps/opps/run_products.py. Absent on a
   *  snapshot cached before v11. */
  products?: RunProduct[];
  /** The plugin's validate-release-readiness verdict for this run, or
   *  absent/null when it has never been validated
   *  (apps/opps/release_readiness.py). */
  release_readiness?: ReleaseReadiness | null;
}

export interface ReleaseReadinessItem {
  id: string | null;
  area: string | null;
  severity?: string | null;
  owner: string | null;
  detail: string | null;
  fix: string | null;
  /** Plain-language sentence (ACE 2026-10). Preferred over `detail` when present. */
  summary?: string | null;
  /** Plain next step (ACE 2026-10). Preferred over `fix` when present. */
  action?: string | null;
  /** Ids of findings folded into this one. */
  merged?: string[];
}

export interface ReleaseReviewer {
  email: string;
  role: string | null;
}

/** One share action `/ace:release` executes, in `step` order. Only
 *  system/kind are guaranteed; every other field may be null/absent. */
export interface ReleasePlanAction {
  step: number | null;
  id: string | null;
  system: string;
  kind: string;
  email?: string | null;
  target?: string | null;
  role?: string | null;
  title?: string | null;
  url?: string | null;
  scope?: string | null;
  subject?: string | null;
  shared?: boolean;
  cross_workspace?: boolean;
}

export interface ReleasePlan {
  reviewers: ReleaseReviewer[];
  options?: Record<string, boolean>;
  actions: ReleasePlanAction[];
  not_granted: { email: string | null; system: string; reason: string | null }[];
  /** `body` carries the literal `{{ACCEPT_LINK}}`, filled in at release. */
  emails: { to: string; subject: string | null; body: string | null }[];
}

export interface ReleaseReadiness {
  /** The verdict kind; always "release-readiness". */
  kind?: "release-readiness";
  reviewers?: ReleaseReviewer[];
  /** The exact share actions a release runs — only on a READY v2 verdict. */
  release_plan?: ReleasePlan | null;
  verdict: "READY" | "NOT_READY" | "UNREADABLE";
  checked_at: string | null;
  run_last_write: string | null;
  read_only: boolean;
  counts: { blockers: number; warnings: number };
  blockers: ReleaseReadinessItem[];
  warnings: ReleaseReadinessItem[];
  report: { file_id: string; url: string | null } | null;
}

/** Kinds `apps/opps/run_products.py` infers. `document`/`deck`/`sheet` are
 *  Drive files; the rest are live things in another system. */
export type RunProductKind =
  | "document"
  | "deck"
  | "sheet"
  | "commcare_app"
  | "connect_opportunity"
  | "connect_program"
  | "chatbot"
  | "dashboard"
  | "solicitation"
  | "walkthrough"
  | "link";

export interface RunProduct {
  /** `<phase>:<dotted key>` — stable within a run. */
  id: string;
  phase: string;
  /** Dotted path under `products` (list indexes included). */
  key: string;
  kind: RunProductKind;
  title: string;
  subtitle: string | null;
  url: string | null;
  /** Drive file id when the product is a Drive file — opens in the viewer. */
  file_id: string | null;
  facts: { label: string; value: string }[];
  /** The skill that wrote it, per the plugin's attribution; null if unattributed. */
  producer: string | null;
  /** OCS widget credentials, when the chatbot can be embedded. */
  chatbot: { public_id: string; embed_key: string } | null;
  /** The page anyone can open without signing in (a chatbot's chat, a
   *  solicitation), when there is one. */
  public_url?: string | null;
  /** One of the things the public run summary puts in front of a reader —
   *  the replay pops these up as they're built. */
  featured?: boolean;
  /** Keys of later `products` entries that were the same thing (de-duplicated). */
  aliases?: string[];
  /** Screenshots of it, in display order — `apps/opps/output_previews.py`.
   *  Absent on a snapshot cached before previews existed. */
  previews?: ProductPreview[];
}

/** One screenshot of a product. Lives with the phase that BUILT the product,
 *  whoever took it (docs/specs/2026-09-29-output-previews-design.md). */
export interface ProductPreview {
  /** Drive file id — opens through the run's view endpoint. */
  file_id: string;
  name: string;
  caption: string | null;
  mime_type: string;
  /** The skill that took it (Phase 6's app walk, say), or null if unknown. */
  captured_by: string | null;
}

export interface RunSummary {
  run_id: string;
  current_phase: string | null;
  current_phase_display?: string | null;
  current_phase_ordinal?: number | null;
  current_step: string | null;
  current_step_display?: string | null;
  mode: string | null;
  last_actor: string | null;
  last_actor_at: string | null;
  lifecycle_status?: "in_progress" | "complete" | null;
  phases_total?: number;
  phases_done?: number;
  latest_phase_done?: string | null;
  latest_phase_done_display?: string | null;
  latest_phase_done_ordinal?: number | null;
  /** Per-phase status in authored order — [{ordinal, name, status}].
   * Served on the workbench snapshot and /opps/{slug}/runs, but NOT on the
   * opps-list card payload (it would be a few hundred KB nothing renders
   * there — see _serialize_card_runs_summary). Absent on older payloads. */
  phase_states?: { ordinal: number; name: string; status: string }[];
  /** Drive folder id for this run. Lets a row deep-link to the run folder. */
  folder_id?: string | null;
  /** True when any phase status reads as broken. An errored phase counts as
   * non-pending server-side and so lands in `phases_done` — this is what
   * stops such a run rendering as a clean completion. */
  has_error_phase?: boolean;
  /** Where this run's execution stands on canopy's harness, or null when the
   * run was never dispatched there (legacy/local execution). See
   * `src/canopy/runState.ts`. */
  execution?: RunExecution | null;
}

/** One row from <opp>/inputs/decision-overrides.yaml, keyed by row id in
 * OppSnapshot.saved_overrides. Durable (survives the 24h Redis buffer);
 * inert until the ACE plugin learns to read the file. */
export interface SavedDecisionOverride {
  override: string;
  reasoning?: string;
  /** Email — member-only payloads. Never served on the public summary. */
  decided_by?: string;
  /** Display name, always served: attribution is the safety mechanism. */
  decided_by_name?: string;
  /** True for a signed-in editor, false for a self-reported name. */
  decided_by_verified?: boolean;
  decided_at?: string;
  source_run_id?: string;
  /** Row restored to the AI default — inert for the next run, kept visible. */
  is_revert?: boolean;
  /** A reviewer CONFIRMED the value in force, rather than changing it. */
  confirmed?: boolean;
  /** Prior states, newest first. What makes any change undoable. */
  history?: {
    override: string;
    reasoning?: string;
    decided_by_name?: string;
    decided_by_verified?: boolean;
    decided_at?: string;
  }[];
}

export interface OppSnapshot {
  opp: OppCard;
  pdd_body: string;
  runs: RunSummary[];
  selected_run_id: string | null;
  current_run: Run;
  phases: PhaseInfo[];
  /** Injected server-side from inputs/decision-overrides.yaml (#673 PR 2). */
  saved_overrides?: Record<string, SavedDecisionOverride>;
  /** Runs of this opp hidden from `runs` (archived). A deep link to one still loads. */
  archived_run_ids?: string[];
}

/**
 * One artifact as the STEP-DETAIL endpoint returns it (``ArtifactOut`` in
 * apps/opps/schemas.py). Deliberately NOT the ``Artifact`` above: that one
 * is the opp-detail/``Step.artifacts`` shape (``drive_file_id`` /
 * ``drive_web_link`` / ``path``), and the two endpoints genuinely differ.
 * Conflating them is what broke the artifact pane — the pane read
 * ``drive_file_id`` off a payload that only carries ``id``, so it bailed
 * before ever fetching and offered no Drive fallback link.
 */
export interface StepArtifact {
  id: string;
  name: string;
  mime_type: string;
  size_bytes: number | null;
  url: string | null;
  is_text: boolean;
  preview: string | null;
}

/**
 * GET /api/w/{ws}/opps/{slug}/steps/{skill} — ``StepSnapshotOut``.
 *
 * This does NOT extend ``Step``: the v2 endpoint returns a different
 * object, and declaring otherwise made ``skill_name`` / ``display_name`` /
 * ``phase_display`` / ``judge`` silently undefined at runtime.
 *
 * ``judge`` is not on this endpoint (it returns ``verdicts``, which are
 * currently empty for every step — restoring the eval panel needs a
 * backend change and is tracked separately). It stays optional so the
 * pane keeps its existing "no eval for this step" rendering.
 */
export interface StepDetail {
  skill: string;
  phase: string;
  status: string;
  artifact_count: number;
  artifacts: StepArtifact[];
  verdicts: StepVerdict[];
  gate: unknown | null;
  preview: string | null;
  judge?: Judge | null;
}

export interface StepVerdict {
  skill: string;
  phase: string;
  kind: "quick" | "deep" | "monitor";
  score: number;
  verdict: "pass" | "warn" | "fail";
  rationale: string;
  decided_at: string;
}

export interface LinkedChat {
  slug: string;
  title: string;
  updated_at: string;
  owner_email: string;
  source: SessionSource;
  kind: "step" | "opp";
  step_skill: string | null;
  step_skill_display: string | null;
  preview: string;
}

export interface OppCompareSummary {
  score_a: number | null;
  passed_a: boolean | null;
  score_b: number | null;
  passed_b: boolean | null;
  score_delta: number | null;
}

export interface OppCompare {
  a: OppSnapshot;
  b: OppSnapshot;
  summary: OppCompareSummary;
}

export interface Scorecard {
  latest_verdict: Judge | null;
  latest_verdict_variant: "deep" | "monitor" | "quick" | null;
  latest_scorecard_path: string | null;
  latest_scorecard_body: string;
  trend_path: string | null;
  trend_body: string;
}

export interface CreateOppPayload {
  slug: string;
  /** The API field is `title` (OppCreateIn is strict). This said
   *  `display_name`, so every create from the New opp dialog was a 422. */
  title: string;
  idea: string;
  mode: "auto" | "review";
}

export interface CreateOppResponse {
  slug: string;
  working_session_slug: string;
}

export interface WorkingSessionResponse {
  working_session_slug: string;
}

// ---------------------------------------------------------------------------
// Cost & structure types (session-cost and session-structure endpoints have
// opaque v2 response bodies)
// ---------------------------------------------------------------------------

export interface CostTokens {
  input_tokens: number;
  output_tokens: number;
  cache_creation_tokens: number;
  cache_read_tokens: number;
}

export interface CostInvocation {
  start_ts: string | null;
  wall_time_seconds: number;
  estimated_cost_usd: number;
  cost_is_partial: boolean;
  incomplete?: boolean;
  tokens: CostTokens;
}

export interface CostSkill {
  skill_name: string;
  skill_display?: string;
  invocation_count: number;
  wall_time_seconds: number;
  estimated_cost_usd: number;
  cost_is_partial: boolean;
  tokens: CostTokens;
  invocations: CostInvocation[];
}

export interface CostPhase {
  phase_name: string;
  phase_display: string;
  phase_ordinal: number;
  wall_time_seconds: number;
  estimated_cost_usd: number;
  cost_is_partial: boolean;
  tokens: CostTokens;
  skills: CostSkill[];
}

export interface CostRollupPhase {
  phase_name: string;
  phase_display: string;
  phase_ordinal: number;
  wall_time_seconds: number;
  estimated_cost_usd: number;
  cost_is_partial: boolean;
  tokens: CostTokens;
  session_slugs: string[];
}

export interface CostRollup {
  totals: CostTokens & {
    wall_time_seconds: number;
    estimated_cost_usd: number;
    cost_is_partial: boolean;
    cache_hit_ratio: number;
  };
  phases: CostRollupPhase[];
  session_count: number;
  sessions_without_breakdown: number;
}

export type StructureStatus = "ok" | "error" | "incomplete";

export interface StructureTokens {
  input_tokens: number;
  output_tokens: number;
  cache_creation_tokens: number;
  cache_read_tokens: number;
}

export interface StructureToolNode {
  kind: "tool";
  tool_use_id: string;
  tool_name: string;
  label: string;
  started_at: string | null;
  wall_time_seconds: number;
  // Top-level tool rows inherit a share of the parent assistant turn's
  // cost (split evenly across parallel tools) so "where did the money go"
  // is answerable per row. Subagent-internal tools stay at 0 — their
  // cost rolls into the enclosing skill.
  estimated_cost_usd: number;
  cost_is_partial: boolean;
  status: StructureStatus;
  content_preview: string | null;
}

export interface StructureParallelGroup {
  kind: "parallel_group";
  started_at: string | null;
  wall_time_seconds: number;
  children: StructureToolNode[];
}

export interface StructureSkillNode {
  kind: "skill";
  name: string;
  display: string;
  is_subagent: boolean;
  started_at: string | null;
  wall_time_seconds: number;
  estimated_cost_usd: number;
  cost_is_partial: boolean;
  tokens: StructureTokens;
  status: StructureStatus;
  children: StructureChild[];
}

export interface StructureDirectTurnNode {
  kind: "direct_turn";
  started_at: string | null;
  model: string | null;
  estimated_cost_usd: number;
  cost_is_partial: boolean;
  tokens: StructureTokens;
  text_preview: string | null;
}

export type StructureChild =
  | StructureToolNode
  | StructureParallelGroup
  | StructureSkillNode
  | StructureDirectTurnNode;

export interface StructurePhase {
  kind: "phase";
  name: string;
  display: string;
  ordinal: number;
  wall_time_seconds: number;
  estimated_cost_usd: number;
  cost_is_partial: boolean;
  tokens: StructureTokens;
  status: StructureStatus;
  children: StructureChild[];
}

export interface StructureSession {
  wall_time_seconds: number;
  estimated_cost_usd: number;
  cost_is_partial: boolean;
  tokens: StructureTokens;
  status: StructureStatus;
}

export interface StructureTree {
  schema_version: number;
  computed_at?: string;
  session: StructureSession | null;
  phases: StructurePhase[];
  // "canopy-unreachable": the run executed on canopy and its transcript could
  // not be fetched. Distinct from "no-raw-jsonl" (nothing was ever recorded) —
  // nothing is lost, so the UI must not tell the user to re-upload.
  unavailable_reason?: "no-raw-jsonl" | "parse-failed" | "canopy-unreachable";
}

// ---------------------------------------------------------------------------
// Cross-run view types
// ---------------------------------------------------------------------------

export interface PerRunSummary {
  run_id: string;
  mode: string | null;
  started_at: string | null;
  last_actor_at: string | null;
  current_phase: string | null;
  current_step: string | null;
  mean_score: number | null;
  complete_count: number;
  total_count: number;
  phase_scores: Record<
    string,
    { mean_score: number | null; complete: number; total: number }
  >;
  skill_scores: Record<string, number | null>;
  skill_passed: Record<string, boolean | null>;
  skill_status: Record<string, string>;
}

export interface SkillIndexEntry {
  skill_name: string;
  display_name: string;
  phase: string;
  phase_display: string;
  phase_ordinal: number;
  ordinal: number;
  has_judge: boolean;
}

export interface MultiRunSummary {
  per_run: PerRunSummary[];
  skill_index: SkillIndexEntry[];
}
