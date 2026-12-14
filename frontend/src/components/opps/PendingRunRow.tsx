import { useEffect, useState } from "react";
import { Loader2, TriangleAlert, X } from "lucide-react";

import { relativeTime } from "@/lib/relativeTime";

import {
  forgetLibraryRun,
  libraryRunArrived,
  PENDING_SLOW_MS,
  readLibraryRun,
  type PendingLibraryRun,
} from "./pendingLibraryRun";

interface Props {
  workspaceSlug: string;
  oppSlug: string;
  runIds: string[];
}

/**
 * The run the Program design tab just started, shown at the top of the Runs tab
 * until ACE creates it (minutes later). Without it, the person who pressed Start
 * Build Run lands on a list with nothing new in it.
 */
export function PendingRunRow({ workspaceSlug, oppSlug, runIds }: Props) {
  const [run, setRun] = useState<PendingLibraryRun | null>(() => readLibraryRun(workspaceSlug, oppSlug));
  const [now, setNow] = useState(() => Date.now());

  useEffect(() => {
    setRun(readLibraryRun(workspaceSlug, oppSlug));
  }, [workspaceSlug, oppSlug]);

  const arrived = run ? libraryRunArrived(run, runIds) : false;
  useEffect(() => {
    if (run && arrived) forgetLibraryRun(workspaceSlug, oppSlug);
  }, [run, arrived, workspaceSlug, oppSlug]);

  useEffect(() => {
    if (!run || arrived) return;
    const t = window.setInterval(() => setNow(Date.now()), 30_000);
    return () => window.clearInterval(t);
  }, [run, arrived]);

  if (!run || arrived) return null;
  const slow = now - Date.parse(run.startedAt) > PENDING_SLOW_MS;
  const dismiss = () => {
    forgetLibraryRun(workspaceSlug, oppSlug);
    setRun(null);
  };

  return (
    <div
      role="status"
      data-testid="pending-run"
      className="flex items-start gap-3 border-b border-border bg-primary/5 px-4 py-3 text-sm"
    >
      {slow ? (
        <TriangleAlert className="mt-0.5 h-4 w-4 shrink-0 text-amber-500" aria-hidden />
      ) : (
        <Loader2 className="mt-0.5 h-4 w-4 shrink-0 animate-spin text-primary" aria-hidden />
      )}
      <div className="min-w-0 flex-1">
        <p className="font-medium text-foreground">
          {slow ? "Build run not here yet" : "Build run starting"}
          <span className="font-normal text-muted-foreground"> · {run.label}</span>
        </p>
        <p className="mt-0.5 text-xs text-muted-foreground">
          {slow
            ? `Started ${relativeTime(run.startedAt, now)}. ACE has not created it yet; this list updates by itself, or press Refresh.`
            : `Started ${relativeTime(run.startedAt, now)}. ACE is reading the library documents and setting the run up; it appears in this list within a few minutes.`}
        </p>
      </div>
      <button
        type="button"
        onClick={dismiss}
        className="rounded p-1 text-muted-foreground hover:bg-muted hover:text-foreground"
        aria-label="Hide this notice"
      >
        <X className="h-3.5 w-3.5" />
      </button>
    </div>
  );
}
