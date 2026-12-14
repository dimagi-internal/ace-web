/**
 * A build run started from the Program design tab, remembered until the run shows up.
 *
 * `POST …/actions/run` answers at once, but ACE creates the run (its Drive folder,
 * `run_state.yaml`) only minutes later, so the Runs tab the person lands on shows
 * nothing new. The start is kept in sessionStorage, per opp, and the Runs tab shows
 * it as a "starting" row until a run started at or after it appears.
 */

export interface PendingLibraryRun {
  sessionId: string;
  /** "Smallholder Seasonal v0.7" — what the run is being built from. */
  label: string;
  /** ISO-8601, when the start was accepted. */
  startedAt: string;
}

/** After this long without the run appearing, the row says so instead of "starting". */
export const PENDING_SLOW_MS = 20 * 60 * 1000;
/** After this long the remembered start is dropped. */
export const PENDING_FORGET_MS = 6 * 60 * 60 * 1000;
/** A run id carries its start to the minute; the docs are written just before it. */
const RUN_ID_SLACK_MS = 2 * 60 * 1000;

const key = (workspaceSlug: string, oppSlug: string) => `ace:library-run-start:${workspaceSlug}/${oppSlug}`;

function store(): Storage | null {
  try {
    return typeof window !== "undefined" ? window.sessionStorage : null;
  } catch {
    return null;
  }
}

export function rememberLibraryRun(workspaceSlug: string, oppSlug: string, run: PendingLibraryRun): void {
  store()?.setItem(key(workspaceSlug, oppSlug), JSON.stringify(run));
}

export function forgetLibraryRun(workspaceSlug: string, oppSlug: string): void {
  store()?.removeItem(key(workspaceSlug, oppSlug));
}

export function readLibraryRun(workspaceSlug: string, oppSlug: string, now: number = Date.now()): PendingLibraryRun | null {
  const raw = store()?.getItem(key(workspaceSlug, oppSlug));
  if (!raw) return null;
  try {
    const run = JSON.parse(raw) as PendingLibraryRun;
    const at = Date.parse(run.startedAt);
    if (!run.sessionId || Number.isNaN(at) || now - at > PENDING_FORGET_MS) {
      forgetLibraryRun(workspaceSlug, oppSlug);
      return null;
    }
    return run;
  } catch {
    forgetLibraryRun(workspaceSlug, oppSlug);
    return null;
  }
}

/** `20261214-1730` → that minute, UTC (ms), or null for any other run id. */
export function runIdTime(runId: string): number | null {
  const m = /^(\d{4})(\d{2})(\d{2})-(\d{2})(\d{2})/.exec(runId);
  if (!m) return null;
  const [, y, mo, d, h, mi] = m.map(Number);
  return Date.UTC(y, mo - 1, d, h, mi);
}

/** Whether a run started at or after the remembered start is in the list. */
export function libraryRunArrived(run: PendingLibraryRun, runIds: string[]): boolean {
  const at = Date.parse(run.startedAt);
  return runIds.some((id) => {
    const t = runIdTime(id);
    return t !== null && t >= at - RUN_ID_SLACK_MS;
  });
}
