import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Link, useNavigate, useParams, useSearchParams } from "react-router-dom";
import { toast } from "sonner";
import { Clock, ExternalLink, History } from "lucide-react";

import { archiveOppRun, getOpp, unarchiveOppRun } from "../api/opps";
import { dropOpp } from "../api/oppCache";
import { ApiError } from "../api/client";
import type { OppSnapshot } from "../api/types.ws";
import { ForkOppDialog } from "../components/opps/ForkOppDialog";
import { ProgramDesignTab } from "../components/opps/ProgramDesignTab";
import { BuiltFromView, useLibraryBuild } from "../components/opps/BuiltFromPanel";
import { PhaseView } from "../components/views/PhaseView";
import { ErrorState, LoadingSpinner } from "../components/opps/LoadingStates";
import { WorkbenchHeader } from "../components/opps/WorkbenchHeader";
import { RunsTable } from "../components/opps/RunsTable";
import { PendingRunRow } from "../components/opps/PendingRunRow";
import { ViewSwitcher, type ViewTab } from "../components/views/ViewSwitcher";
import { ReleaseReadinessBadge } from "../components/opps/ReleaseReadinessBadge";
import { useReplay } from "../components/replay/useReplay";
import { useOppSocket } from "../hooks/useOppSocket";
import { useViewMode } from "../hooks/useViewMode";
import { ClonedToBanner } from "@/components/opps/ClonedToBanner";
import { DriveIncompleteNotice } from "@/components/opps/DriveUnreadable";
import { OppSimulationsList, useOppSimulations } from "@/components/simulation/OppSimulations";
import { simulationPath } from "@/api/simulations";
import {
  LineageFilterBar,
  LineageProvider,
  LineageStrip,
  useDecisionLineage,
} from "@/components/opps/decisions/lineage/Lineage";
import type { LineageFilter } from "@/components/opps/decisions/lineage/lineageDisplay";

// Per-opp view tabs. Phases is THE per-run view (Jon, 2026-10-02: "The
// Phases UI is all I use"): the old Workbench tab is gone, and the step
// detail it hosted opens inside Phases instead. A `?view=workbench` on an
// old link fails `useViewMode`'s validation and lands on Phases.
const VIEW_TABS: ViewTab[] = [
  { kind: "phase", label: "Phases" },
  // Cross-run view. Every other tab is scoped to ONE run; this is the only
  // place the opp's whole run history is comparable side by side. It reads
  // `snapshot.runs`, which the page already loads for the run selector, so
  // the tab costs no additional fetch.
  { kind: "runs", label: "Runs" },
  // The PovGrad content library's program page, framed from canopy; its
  // "Start a build run" starts `/ace:run <ws>/<slug>` with the generated docs.
  { kind: "design", label: "Program design" },
];

// Shown only for a run that was built from a content-library program: the
// program, components and settings it was given (apps/opps/library_build.py).
// "(this run)" sets it apart from Program design, which shows the opp's
// program now (the input of the next run). The `built` view key stays, so
// `?view=built` links keep working.
const BUILT_FROM_TAB: ViewTab = { kind: "built", label: "Built from (this run)" };

// Cheap human form for the initial loading label, before the API
// returns the real display_name. "leep-paint-collection" → "Leep Paint
// Collection". Ugly enough to be obvious it's a fallback if the slug
// doesn't have words in it.
function humanizeSlug(slug: string): string {
  if (!slug) return "opp";
  return slug
    .split(/[-_]/)
    .map((p) => (p ? p[0].toUpperCase() + p.slice(1) : ""))
    .join(" ");
}

type LoadState =
  | { kind: "loading" }
  | { kind: "error"; message: string; code: string | null }
  | { kind: "loaded"; snapshot: OppSnapshot };

/**
 * One opp, one run: the Phases view (default) and the cross-run Runs table.
 *
 * Routes: `/w/<ws>/opps/<slug>` (latest run), `…/runs/<run>`, and the step
 * deep links `…/runs/<run>/steps/<skill>` and `…/opps/<slug>/steps/<skill>`
 * (latest run) — a step link always lands on Phases with that step's detail
 * open, whatever `?view=` it carries.
 */
export default function OppRunPage() {
  const { slug = "", runId: pathRunId, skill, workspaceSlug } = useParams();
  const [searchParams, setSearchParams] = useSearchParams();
  const navigate = useNavigate();
  // ?run_id= query param takes precedence; fall back to :runId path segment
  // (kept for backwards-compat with existing /opps/:slug/runs/:runId routes).
  const runId = searchParams.get("run_id") ?? pathRunId;
  const { view: tabView, setView } = useViewMode("phase");
  // A step link is a Phases address: the step detail lives there.
  const view = skill ? "phase" : tabView;
  const [state, setState] = useState<LoadState>({ kind: "loading" });
  // The opp's time-based simulations: listed under the Runs table and linked
  // from the tab row. Fetched beside the snapshot, never blocking it.
  const simulations = useOppSimulations(workspaceSlug ?? "", slug);
  // Replay is started from the tab row but plays on the Phases view, so the
  // page owns it. Lazily fetched — costs nothing until someone presses it.
  const replay = useReplay(
    workspaceSlug ?? "",
    slug,
    state.kind === "loaded" ? state.snapshot.current_run.run_id : null,
  );

  // Decision lineage: where this run's decisions came from (the runs it was
  // forked / seeded / cloned from). Fetched beside the snapshot, never
  // blocking it; the filter narrows every phase's decisions panel.
  const [lineageScope, setLineageScope] = useState<"lineage" | "opp">("lineage");
  // An opp with no runs is shown through a placeholder run that has no lineage
  // to read (asking is a 404); one with only archived runs still has a real run.
  const lineage = useDecisionLineage(
    workspaceSlug ?? "",
    slug,
    state.kind === "loaded" &&
      (state.snapshot.runs.length > 0 || (state.snapshot.archived_run_ids ?? []).length > 0)
      ? state.snapshot.current_run.run_id
      : null,
    lineageScope,
  );
  const [lineageFilter, setLineageFilter] = useState<LineageFilter>("all");
  // What this run was built from (the content library), if anything. The tab
  // appears only when there is something to show.
  const libraryBuild = useLibraryBuild(
    workspaceSlug ?? "",
    state.kind === "loaded" ? slug : "",
    state.kind === "loaded" ? state.snapshot.current_run.run_id : null,
  );
  const liveDecisionIds = useMemo(
    () =>
      state.kind === "loaded"
        ? state.snapshot.current_run.decisions.filter((d) => !d.superseded_by).map((d) => d.id)
        : [],
    [state],
  );

  // ?fork=<phase> — auto-open ForkOppDialog when a deep-link lands here.
  const forkPhaseQuery = searchParams.get("fork");
  const [autoForkOpen, setAutoForkOpen] = useState(false);

  useEffect(() => {
    if (forkPhaseQuery && state.kind === "loaded") {
      setAutoForkOpen(true);
    }
  }, [forkPhaseQuery, state.kind]);

  const handleAutoForkClose = useCallback(
    (next: boolean) => {
      setAutoForkOpen(next);
      if (!next) {
        // Clear ?fork= so a later refetch doesn't re-open the dialog.
        const params = new URLSearchParams(searchParams);
        params.delete("fork");
        setSearchParams(params, { replace: true });
      }
    },
    [searchParams, setSearchParams],
  );

  const load = useCallback(
    (opts: { silent?: boolean; force?: boolean } = {}) => {
      if (!opts.silent) {
        setState({ kind: "loading" });
      }
      getOpp(workspaceSlug ?? "", slug, runId ?? undefined, { force: opts.force })
        .then((snapshot) => {
          setState({ kind: "loaded", snapshot });
        })
        .catch((err) => {
          // On silent refresh failure, keep the current state so the UI
          // doesn't flip from "loaded" to "error" on a transient network blip.
          if (!opts.silent) {
            setState({
              kind: "error",
              message: String(err?.message ?? err),
              code: err instanceof ApiError ? err.code : null,
            });
          }
        });
    },
    [slug, runId, workspaceSlug],
  );

  // The run id the pin effect below wrote into the URL. That changes
  // `runId`, and with it `load` — but the snapshot on screen already IS
  // that run, so refetching would only put the spinner back up for a
  // second round-trip (measured 2026-09-29: ~48s on a cold opp, after the
  // ~50s first load).
  const pinnedRunId = useRef<string | null>(null);

  useEffect(() => {
    if (runId && runId === pinnedRunId.current) {
      pinnedRunId.current = null;
      return;
    }
    load();
  }, [load]);

  // Subscribe to the per-opp WebSocket for shared decision edits/reverts.
  // Opp freshness comes from the Drive-backed opp cache
  // (docs/architecture/opp-workbench.md), not the socket.
  const decisionEditRef = useRef<((edit: { row_id: string; new_answer: string; override_reasoning?: string; editor_email: string; editor_name: string }) => void) | null>(null);
  const decisionRevertRef = useRef<((data: { row_id: string }) => void) | null>(null);

  const { sendDecisionEdit, sendDecisionRevert } = useOppSocket({
    workspaceSlug: workspaceSlug ?? "",
    slug,
    runId,
    onDecisionEdited: (edit) => {
      decisionEditRef.current?.(edit);
    },
    onDecisionReverted: (data) => {
      decisionRevertRef.current?.(data);
    },
  });

  // Pin the resolved run id into the URL on first load when the user
  // arrived without one (e.g. /opps/<slug> from the list page). The
  // backend already picks the latest run, but the URL stayed bare —
  // making bookmarks / shares ambiguous and the run selector look
  // unselected. `replace: true` so we don't pollute the back stack.
  useEffect(() => {
    if (state.kind !== "loaded") return;
    if (runId) return;
    const resolved =
      state.snapshot.selected_run_id ?? state.snapshot.current_run.run_id;
    if (resolved) {
      pinnedRunId.current = resolved;
      // Merge, never replace: a bare object drops every other param, so a
      // shared link like ?view=runs or ?phase=... silently landed on the
      // default view the moment this effect pinned the run id.
      setSearchParams(
        (params) => {
          const next = new URLSearchParams(params);
          next.set("run_id", resolved);
          return next;
        },
        { replace: true },
      );
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [state.kind]);

  if (state.kind === "loading")
    return <LoadingSpinner label={`Loading ${humanizeSlug(slug)}…`} />;
  if (state.kind === "error") return <ErrorState message={state.message} code={state.code} onRetry={() => load()} />;

  const { snapshot } = state;
  const loadedRunId = snapshot.current_run.run_id;

  // ── Step deep links ───────────────────────────────────────────────────
  // The open step lives in the URL PATH (`…/runs/<run>/steps/<skill>`), so a
  // step is a shareable address and Back closes it. Every link keeps the
  // current query (run_id, phase…) minus `view`: a step is a Phases address.
  const oppBase = `/w/${workspaceSlug}/opps/${encodeURIComponent(slug)}`;
  const runPath = (rid: string) => (rid ? `${oppBase}/runs/${encodeURIComponent(rid)}` : oppBase);
  const query = (edit: (p: URLSearchParams) => void) => {
    const p = new URLSearchParams(searchParams);
    p.delete("view");
    edit(p);
    const s = p.toString();
    return s ? `?${s}` : "";
  };
  const stepHref = (stepSkill: string, phase: string) =>
    `${runPath(loadedRunId)}/steps/${encodeURIComponent(stepSkill)}${query((p) => p.set("phase", phase))}`;
  const closeStep = (phase?: string) =>
    navigate(`${runPath(loadedRunId)}${query((p) => phase && p.set("phase", phase))}`);
  const changeView = (k: typeof view) => {
    if (!skill) return setView(k);
    // Leaving Phases from a step address: drop the step from the path too,
    // or the page would keep forcing Phases.
    navigate(`${runPath(loadedRunId)}${query((p) => k !== "phase" && p.set("view", k))}`);
  };

  const setRunArchived = async (archiveRunId: string, archived: boolean) => {
    try {
      if (archived) await archiveOppRun(workspaceSlug ?? "", slug, archiveRunId);
      else await unarchiveOppRun(workspaceSlug ?? "", slug, archiveRunId);
      dropOpp(slug);
      toast.success(`${archived ? "Archived" : "Unarchived"} run ${archiveRunId}`);
      load({ silent: true, force: true });
    } catch (e) {
      toast.error(`${archived ? "Archive" : "Unarchive"} failed: ${e instanceof Error ? e.message : String(e)}`);
    }
  };

  return (
    <div className="flex h-full flex-col bg-background text-foreground">
      <WorkbenchHeader
        opp={snapshot.opp}
        run={snapshot.current_run}
        runs={snapshot.runs ?? []}
        selectedRunId={snapshot.selected_run_id ?? null}
        onRunChange={(id) =>
          // From a step address, keep the step open in the other run (the
          // path names the run, so it has to change with it).
          skill
            ? navigate(`${runPath(id)}/steps/${encodeURIComponent(skill)}`)
            : setSearchParams({ run_id: id })
        }
        onRefresh={() => load({ force: true })}
        onRunDeleted={(deletedRunId) => {
          // The just-trashed run is gone from Drive. If the URL pins it
          // (either as ?run_id= or as a /runs/<id> path segment), the next
          // snapshot fetch 404s. Always clear ?run_id; ALSO navigate off
          // the path segment when it matches the deleted run, otherwise
          // load() to refresh the runs strip.
          if (pathRunId && pathRunId === deletedRunId && workspaceSlug && slug) {
            // navigate replaces the URL, which also clears any ?run_id query.
            navigate(`/w/${workspaceSlug}/opps/${slug}`, { replace: true });
            return;
          }
          setSearchParams({}, { replace: true });
          load();
        }}
        onJumpToPhases={() => setView("phase")}
        workspaceSlug={workspaceSlug ?? ""}
      />
      {snapshot.drive_incomplete && (
        <DriveIncompleteNotice onRetry={() => load({ force: true })} className="border-x-0 border-t-0 px-6" />
      )}
      <ClonedToBanner
        workspaceSlug={workspaceSlug ?? ""}
        slug={slug}
        runId={snapshot.current_run.run_id}
      />
      {(snapshot.archived_run_ids ?? []).includes(snapshot.current_run.run_id) && (
        <div className="flex items-center gap-3 border-b border-border bg-muted/50 px-6 py-2 text-xs text-muted-foreground">
          <span>This run is archived: it is hidden from the opp list and Runs tab.</span>
          <button
            type="button"
            className="underline hover:text-foreground"
            onClick={() => setRunArchived(snapshot.current_run.run_id, false)}
          >
            Unarchive
          </button>
          <Link
            to={`/w/${workspaceSlug}/archive`}
            className="underline hover:text-foreground"
          >
            Archived runs
          </Link>
        </div>
      )}
      {lineage && lineage.chain.length > 1 && (
        <div className="flex flex-wrap items-center justify-between gap-x-6 gap-y-2 border-b border-border bg-background px-6 py-2">
          <LineageStrip lineage={lineage} plain={false} onScopeChange={setLineageScope} />
          <LineageFilterBar
            lineage={lineage}
            ids={liveDecisionIds}
            filter={lineageFilter}
            onChange={setLineageFilter}
          />
        </div>
      )}
      <div className="flex items-center border-b border-border bg-background">
        <ViewSwitcher
          current={view}
          tabs={
            libraryBuild.build?.found || view === "built"
              ? [...VIEW_TABS, BUILT_FROM_TAB]
              : VIEW_TABS
          }
          onChange={changeView}
        />
        {!(replay.active && view === "phase") && (
          <button
            type="button"
            onClick={() => {
              setView("phase");
              if (!replay.active) replay.start();
            }}
            className="ml-auto flex items-center gap-1.5 px-3 text-xs text-muted-foreground transition hover:text-foreground"
          >
            <History className="h-3 w-3" />
            {replay.active ? "Back to replay" : "Replay this run"}
          </button>
        )}
        {simulations && simulations.length > 0 && (
          <Link
            to={
              simulations.length === 1
                ? simulationPath(workspaceSlug ?? "", slug, simulations[0].id)
                : `${runPath(loadedRunId)}?view=runs#simulations`
            }
            data-testid="opp-simulations-link"
            className={`${replay.active && view === "phase" ? "ml-auto " : ""}flex items-center gap-1.5 px-3 text-xs text-muted-foreground transition hover:text-foreground`}
          >
            <Clock className="h-3 w-3" />
            {simulations.length === 1 ? "Simulation" : `Simulations (${simulations.length})`}
          </Link>
        )}
        <div className={replay.active && view === "phase" && !(simulations && simulations.length > 0) ? "ml-auto" : ""}>
          <ReleaseReadinessBadge readiness={snapshot.current_run.release_readiness} />
        </div>
        <a
          href={`/ace/opps/${workspaceSlug}/${slug}/runs/${snapshot.current_run.run_id}/summary`}
          target="_blank"
          rel="noopener noreferrer"
          className="flex items-center gap-1.5 px-6 text-xs text-muted-foreground hover:text-foreground transition"
        >
          Summary
          <ExternalLink className="h-3 w-3" />
        </a>
      </div>
      {view === "runs" && (
        <div className="min-h-0 flex-1 overflow-y-auto">
          <PendingRunRow
            workspaceSlug={workspaceSlug ?? ""}
            oppSlug={slug}
            runIds={(snapshot.runs ?? []).map((r) => r.run_id)}
          />
          <RunsTable
            runs={snapshot.runs ?? []}
            workspaceSlug={workspaceSlug ?? ""}
            oppSlug={slug}
            selectedRunId={snapshot.selected_run_id ?? snapshot.current_run.run_id}
            // Switch the workbench's run in place rather than navigating —
            // same handler the run dropdown already uses.
            onSelect={(id) => setSearchParams({ run_id: id, view: "runs" })}
            // Jump to that phase, for that run, in the Phases view. Both the
            // run and the phase go in the URL so the destination is a real
            // address someone can share, not transient component state.
            onOpenPhase={(id, phaseName) =>
              setSearchParams({ run_id: id, view: "phase", phase: phaseName })
            }
            onArchive={(id) => setRunArchived(id, true)}
            onCompare={(base, head) =>
              navigate(
                `/w/${workspaceSlug}/opps/${encodeURIComponent(slug)}/compare?base=${encodeURIComponent(
                  base,
                )}&head=${encodeURIComponent(head)}`,
              )
            }
          />
          <OppSimulationsList workspaceSlug={workspaceSlug ?? ""} sims={simulations ?? []} />
        </div>
      )}
      {view === "design" && (
        <div className="flex min-h-0 flex-1 flex-col">
          <ProgramDesignTab workspaceSlug={workspaceSlug ?? ""} oppSlug={slug} />
        </div>
      )}
      {view === "built" && (
        <div className="min-h-0 flex-1 overflow-y-auto">
          <BuiltFromView
            workspaceSlug={workspaceSlug ?? ""}
            oppSlug={slug}
            runId={loadedRunId}
          />
        </div>
      )}
      {view === "phase" && (
        <div className="min-h-0 flex-1">
          <LineageProvider
            value={{ lineage, filter: lineageFilter, setFilter: setLineageFilter, plain: false }}
          >
          <PhaseView
            replay={replay}
            snapshot={snapshot}
            oppSlug={slug}
            workspaceSlug={workspaceSlug ?? ""}
            sendDecisionEdit={sendDecisionEdit}
            sendDecisionRevert={sendDecisionRevert}
            onRemoteDecisionEdit={decisionEditRef}
            onRemoteDecisionRevert={decisionRevertRef}
            openSkill={skill ?? null}
            stepHref={stepHref}
            onCloseStep={closeStep}
          />
          </LineageProvider>
        </div>
      )}
      {forkPhaseQuery && (
        <ForkOppDialog
          open={autoForkOpen}
          onOpenChange={handleAutoForkClose}
          sourceSlug={snapshot.opp.slug}
          sourceRunId={snapshot.current_run.run_id}
          forkAtPhase={forkPhaseQuery}
          forkAtPhaseDisplay={
            snapshot.phases.find((p) => p.name === forkPhaseQuery)?.display_name ??
            forkPhaseQuery
          }
          sourceLastActorAt={null}
        />
      )}
    </div>
  );
}
