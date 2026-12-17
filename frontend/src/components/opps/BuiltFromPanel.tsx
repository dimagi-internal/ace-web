import { useEffect, useState } from "react";
import { ChevronDown, ChevronRight, ExternalLink, FileJson, LibraryBig } from "lucide-react";

import {
  formatBuildDate,
  getLibraryBuildCached,
  type LibraryBuild,
  type LibraryBuildComponent,
} from "@/api/libraryBuild";
import { getLibraryProgram, type LibraryProgram } from "@/api/libraryRun";
import { formatRunId } from "@/lib/format";
import { cn } from "@/lib/utils";

/**
 * "Built from": the content-library program behind a run (or behind the next
 * run), read back from the program file the library wrote into the opp's
 * inputs. Written for the person designing the program — names, chosen ways
 * of running each component, and the settings they picked; never keys.
 *
 * `BuiltFromPanel` is the full view (the run page's Built from tab, and the
 * expanded strip on the Program design tab); `BuiltFromStrip` is the
 * one-line, expandable summary above the framed library.
 */

/** How many set settings a component shows before "+N more". */
export const SETTINGS_PREVIEW = 3;

export function useLibraryBuild(
  workspaceSlug: string,
  oppSlug: string,
  runId?: string | null,
): { build: LibraryBuild | null; error: string | null; loading: boolean } {
  const [state, setState] = useState<{
    build: LibraryBuild | null;
    error: string | null;
    loading: boolean;
  }>({ build: null, error: null, loading: true });

  useEffect(() => {
    let live = true;
    if (!workspaceSlug || !oppSlug) return;
    setState({ build: null, error: null, loading: true });
    getLibraryBuildCached(workspaceSlug, oppSlug, runId)
      .then((build) => live && setState({ build, error: null, loading: false }))
      .catch(
        (e: Error) => live && setState({ build: null, error: e.message, loading: false }),
      );
    return () => {
      live = false;
    };
  }, [workspaceSlug, oppSlug, runId]);

  return state;
}

function ExternalButton({
  href,
  children,
  testId,
}: {
  href: string;
  children: React.ReactNode;
  testId?: string;
}) {
  if (!href) return null;
  return (
    <a
      href={href}
      target="_blank"
      rel="noopener noreferrer"
      data-testid={testId}
      className="inline-flex items-center gap-1.5 rounded-md border border-border bg-background px-2.5 py-1 text-xs font-medium text-foreground shadow-xs transition hover:bg-muted"
    >
      {children}
    </a>
  );
}

function Stat({ value, label }: { value: React.ReactNode; label: string }) {
  return (
    <div className="flex flex-col gap-0.5 rounded-lg border border-border bg-muted/30 px-3 py-2">
      <span className="text-lg font-semibold tabular-nums leading-tight text-foreground">
        {value}
      </span>
      <span className="text-[11px] text-muted-foreground">{label}</span>
    </div>
  );
}

function ComponentRow({ component }: { component: LibraryBuildComponent }) {
  const [open, setOpen] = useState(false);
  const chosen = (component.settings ?? []).filter((s) => s.set);
  const shown = open ? chosen : chosen.slice(0, SETTINGS_PREVIEW);
  const more = chosen.length - SETTINGS_PREVIEW;

  if (!component.enabled) {
    return (
      <li className="flex items-baseline justify-between gap-4 py-2.5" data-testid="built-from-component">
        <span className="text-sm text-muted-foreground line-through decoration-muted-foreground/40">
          {component.name}
        </span>
        <span className="shrink-0 text-xs italic text-muted-foreground">Not used</span>
      </li>
    );
  }

  return (
    <li className="py-2.5" data-testid="built-from-component">
      <div className="flex flex-wrap items-baseline gap-x-2 gap-y-0.5">
        <span className="text-sm font-medium text-foreground">{component.name}</span>
        {component.variant && (
          <span className="text-sm text-muted-foreground">· {component.variant}</span>
        )}
      </div>
      {shown.length > 0 && (
        <ul className="mt-1 space-y-0.5">
          {shown.map((s, i) => (
            <li key={`${s.label}-${i}`} className="text-xs leading-relaxed text-muted-foreground">
              <span className="text-foreground/80">{s.label}:</span> {s.text}
            </li>
          ))}
        </ul>
      )}
      {more > 0 && (
        <button
          type="button"
          onClick={() => setOpen((v) => !v)}
          className="mt-1 text-xs font-medium text-primary hover:underline"
          aria-expanded={open}
        >
          {open ? "Show fewer" : `+${more} more`}
        </button>
      )}
    </li>
  );
}

function OpenQuestions({ build }: { build: LibraryBuild }) {
  const [open, setOpen] = useState(false);
  const questions = build.open_questions ?? [];
  if (questions.length === 0) return null;
  return (
    <section>
      <button
        type="button"
        onClick={() => setOpen((v) => !v)}
        aria-expanded={open}
        className="flex items-center gap-1 text-[11px] font-medium uppercase tracking-[0.2em] text-muted-foreground hover:text-foreground"
      >
        {open ? <ChevronDown className="h-3 w-3" /> : <ChevronRight className="h-3 w-3" />}
        Still open in the library ({questions.length})
      </button>
      {open && (
        <ul className="mt-3 space-y-2">
          {questions.map((q, i) => (
            <li key={i} className="text-sm leading-snug text-foreground">
              {q.title}
              {q.components && q.components.length > 0 && (
                <span className="ml-1 text-xs text-muted-foreground">
                  ({q.components.join(", ")})
                </span>
              )}
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

export function BuiltFromPanel({
  build,
  className,
}: {
  build: LibraryBuild;
  className?: string;
}) {
  const program = build.program;
  if (!build.found || !program) return null;
  const counts = build.counts;
  const date = formatBuildDate(build.generated_at);

  return (
    <div className={cn("flex flex-col gap-6", className)} data-testid="built-from-panel">
      <header className="flex flex-col gap-3">
        <p className="flex items-center gap-1.5 text-[11px] font-medium uppercase tracking-[0.2em] text-muted-foreground">
          <LibraryBig className="h-3.5 w-3.5" />
          Built from the content library
        </p>
        <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1">
          <h2
            className="text-xl font-semibold tracking-tight text-foreground"
            title={program.key ? `Library key: ${program.key}` : undefined}
          >
            {program.name || program.key}
            {program.version && (
              <>
                {" "}
                <span className="font-normal text-muted-foreground">{program.version}</span>
              </>
            )}
          </h2>
          {program.status && (
            <span className="rounded-full border border-border px-2 py-0.5 text-[11px] capitalize text-muted-foreground">
              {program.status}
            </span>
          )}
        </div>
        <p className="text-sm text-muted-foreground">
          {[
            build.library_version && `Library ${build.library_version}`,
            date && `Sent ${date}`,
            program.replaces && `Replaces ${program.replaces}`,
          ]
            .filter(Boolean)
            .join(" · ")}
        </p>
        {build.superseded && (
          <p className="text-xs text-muted-foreground">
            A newer build from the library has since replaced this one for the next run.
          </p>
        )}
        <div className="flex flex-wrap gap-2">
          <ExternalButton href={build.library_program_url} testId="built-from-library-link">
            <LibraryBig className="h-3.5 w-3.5" />
            Open in the library
            <ExternalLink className="h-3 w-3 text-muted-foreground" />
          </ExternalButton>
          {build.file?.url && (
            <ExternalButton href={build.file.url} testId="built-from-file-link">
              <FileJson className="h-3.5 w-3.5" />
              Program file
              <ExternalLink className="h-3 w-3 text-muted-foreground" />
            </ExternalButton>
          )}
        </div>
      </header>

      {counts && (
        <div className="grid grid-cols-3 gap-2 sm:max-w-lg" data-testid="built-from-counts">
          <Stat
            value={
              <>
                {counts.components_on}
                <span className="text-sm font-normal text-muted-foreground">
                  {" "}
                  of {counts.components_total}
                </span>
              </>
            }
            label="components used"
          />
          <Stat value={counts.settings_set} label="settings chosen" />
          <Stat value={counts.open_questions} label="questions still open" />
        </div>
      )}

      <div className="grid gap-x-10 gap-y-6 lg:grid-cols-2">
        {(build.phases ?? []).map((phase) => (
          <section key={phase.key} data-testid={`built-from-phase-${phase.key}`}>
            <h3 className="flex items-baseline justify-between border-b border-border pb-2 text-[11px] font-medium uppercase tracking-[0.2em] text-muted-foreground">
              <span>{phase.label}</span>
              <span className="tabular-nums normal-case tracking-normal">
                {(phase.components ?? []).filter((c) => c.enabled).length} of{" "}
                {(phase.components ?? []).length}
              </span>
            </h3>
            <ul className="divide-y divide-border/60">
              {(phase.components ?? []).map((c, i) => (
                <ComponentRow key={`${c.name}-${i}`} component={c} />
              ))}
            </ul>
          </section>
        ))}
      </div>

      <OpenQuestions build={build} />
    </div>
  );
}

/** The opp's linked library program, or null while loading or on failure
 *  (the note it feeds is optional, so a failed read just leaves it out). */
function useLinkedProgram(workspaceSlug: string, oppSlug: string): LibraryProgram | null {
  const [link, setLink] = useState<LibraryProgram | null>(null);
  useEffect(() => {
    let live = true;
    if (!workspaceSlug || !oppSlug) return;
    setLink(null);
    getLibraryProgram(workspaceSlug, oppSlug)
      .then((l) => live && setLink(l))
      .catch(() => live && setLink(null));
    return () => {
      live = false;
    };
  }, [workspaceSlug, oppSlug]);
  return link;
}

/** "20261217-0038 (Dec 17, 12:38 AM)": the id the URL carries, plus the
 *  date the run dropdown shows. */
export function runLabel(runId: string): string {
  const friendly = formatRunId(runId);
  return friendly === runId ? runId : `${runId} (${friendly})`;
}

/**
 * The run page's "Built from (this run)" tab body: what the run picked in the
 * run dropdown was given when Start was pressed, or a plain sentence when the
 * run was not built from the library. When the opp has since been linked to a
 * different program, a quiet note says the Program design tab shows that one
 * and that it feeds the next run, not this one.
 */
export function BuiltFromView({
  workspaceSlug,
  oppSlug,
  runId,
}: {
  workspaceSlug: string;
  oppSlug: string;
  runId: string;
}) {
  const { build, error, loading } = useLibraryBuild(workspaceSlug, oppSlug, runId);
  const link = useLinkedProgram(workspaceSlug, oppSlug);
  const runKey = build?.found ? build.program?.key : null;
  const linkedKey = link?.library_program_id;
  const linkedDiffers = Boolean(runKey && linkedKey && linkedKey !== runKey);
  return (
    <div className="mx-auto w-full max-w-5xl px-6 py-8">
      <p className="mb-6 text-sm text-foreground" data-testid="built-from-intro">
        What run {runLabel(runId)} was built from: the program design as it was when Start was
        pressed.
      </p>
      {linkedDiffers && (
        <p
          className="-mt-4 mb-6 text-xs text-muted-foreground"
          data-testid="built-from-linked-differs"
        >
          The Program design tab now shows{" "}
          {link?.library_program_label || "a different program"}; changes there affect the next
          run, not this one.
        </p>
      )}
      {loading && <p className="text-sm text-muted-foreground">Loading what this run was built from…</p>}
      {error && <p className="text-sm text-destructive">{error}</p>}
      {build && !build.found && (
        <p className="text-sm text-muted-foreground" data-testid="built-from-none">
          {build.reason}
        </p>
      )}
      {build?.found && <BuiltFromPanel build={build} />}
    </div>
  );
}

/**
 * One line above the framed library: what the latest build sent to ACE, the
 * input the next run reads. Expands to the full panel. Renders nothing until
 * a build exists.
 */
export function BuiltFromStrip({
  workspaceSlug,
  oppSlug,
  programId,
}: {
  workspaceSlug: string;
  oppSlug: string;
  /** The opp's linked program: the strip shows only a build input made
   *  from it (after Change program, the old program's input would mislead). */
  programId?: string | null;
}) {
  const { build } = useLibraryBuild(workspaceSlug, oppSlug, null);
  const [open, setOpen] = useState(false);
  if (!build?.found || !build.program) return null;
  if (programId !== undefined && build.program.key !== programId) return null;
  const p = build.program;
  const parts = [
    [p.name || p.key, p.version].filter(Boolean).join(" "),
    build.library_version && `library ${build.library_version}`,
    formatBuildDate(build.generated_at, true),
  ].filter(Boolean);

  return (
    <div className="border-b border-border bg-muted/30" data-testid="built-from-strip">
      <button
        type="button"
        onClick={() => setOpen((v) => !v)}
        aria-expanded={open}
        className="flex w-full items-center gap-2 px-6 py-2 text-left text-xs text-muted-foreground transition hover:text-foreground"
      >
        {open ? (
          <ChevronDown className="h-3.5 w-3.5 shrink-0" />
        ) : (
          <ChevronRight className="h-3.5 w-3.5 shrink-0" />
        )}
        <span className="font-medium text-foreground">Last build started from:</span>
        <span className="truncate">{parts.join(" · ")}</span>
      </button>
      {open && (
        <div className="max-h-[60vh] overflow-y-auto border-t border-border bg-background px-6 py-6">
          <BuiltFromPanel build={build} />
        </div>
      )}
    </div>
  );
}
