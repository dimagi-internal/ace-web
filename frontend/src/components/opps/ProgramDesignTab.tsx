import { useEffect, useRef, useState, type ReactNode } from "react";
import { useNavigate } from "react-router-dom";
import { toast } from "sonner";
import { ExternalLink } from "lucide-react";
import { Button, Input } from "canopy-ui/ui";

import {
  getLibraryProgram,
  LibraryRunRefused,
  setLibraryProgram,
  startLibraryRun,
  type LibraryProgram,
} from "@/api/libraryRun";
import { getCsrfToken } from "@/api/csrf";
import { dropLibraryBuildCache } from "@/api/libraryBuild";
import { BuiltFromStrip, useLibraryBuild } from "@/components/opps/BuiltFromPanel";
import { rememberLibraryRun } from "./pendingLibraryRun";
import { loadCanopyEmbed, type CanopyAppEvent, type MountedApp } from "@/canopy/embedApp";

/**
 * The opp's "Program design" tab: the PovGrad content library, framed from
 * canopy (workspace `connect`, app `povgrad-library`).
 *
 * - Linked: the library's `program` page for the opp's program. Pressing
 *   **Start Build Run** there emits `start-run`, which this tab forwards to
 *   `POST …/opps/<slug>/actions/run`.
 * - Choosing (no program yet, or **Change program**): the library's
 *   `programs` page. **Use This Program** on a card, or on a program just
 *   created there, emits `link-program` with the program's key, name and
 *   version; this tab saves the link (`PUT …/library-program`) and the frame,
 *   which has already moved to that program's builder, stays as it is.
 *
 * The library page names the program it sends, so the header shows the
 * program's name and version from the moment it is linked, never its key.
 *
 * Spec: ace docs/superpowers/specs/2026-12-10-povgrad-library-app-and-ace-web-embed.md § 4.
 */

/** The page ace-web registers its token endpoint under for app embeds. */
export function canopyTokenUrl(): string {
  const prefix = (import.meta.env.BASE_URL ?? "/").replace(/\/$/, "");
  return `${prefix}/api/canopy/token?page=app`;
}

function absoluteBase(base: string): string {
  if (/^https?:\/\//.test(base)) return base.replace(/\/$/, "");
  return new URL(base || "/", window.location.origin).toString().replace(/\/$/, "");
}

function newIdempotencyKey(): string {
  if (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function") {
    return crypto.randomUUID();
  }
  return `k-${Date.now()}-${Math.random().toString(36).slice(2)}`;
}

interface Props {
  workspaceSlug: string;
  oppSlug: string;
}

type State =
  | { kind: "loading" }
  | { kind: "error"; message: string }
  | { kind: "loaded"; link: LibraryProgram };

export function ProgramDesignTab({ workspaceSlug, oppSlug }: Props) {
  const [state, setState] = useState<State>({ kind: "loading" });

  useEffect(() => {
    let live = true;
    setState({ kind: "loading" });
    getLibraryProgram(workspaceSlug, oppSlug)
      .then((link) => live && setState({ kind: "loaded", link }))
      .catch((e: Error) => live && setState({ kind: "error", message: e.message }));
    return () => {
      live = false;
    };
  }, [workspaceSlug, oppSlug]);

  if (state.kind === "loading") {
    return <p className="p-6 text-sm text-muted-foreground">Loading program design…</p>;
  }
  if (state.kind === "error") {
    return <p className="p-6 text-sm text-destructive">{state.message}</p>;
  }
  return (
    <ProgramDesign
      initial={state.link}
      workspaceSlug={workspaceSlug}
      oppSlug={oppSlug}
    />
  );
}

/**
 * What a person reads for the linked program: its name and version
 * ("Smallholder Seasonal v0.7"), never the key. The server keeps the name the
 * library sent when the program was linked or run; for an opp linked before
 * that, the latest build's program file names it when it is the same program.
 * Null when neither does.
 */
export function linkedProgramLabel(
  link: LibraryProgram,
  build: { found?: boolean; program?: { key?: string; name?: string; version?: string } | null } | null,
): string | null {
  if (link.library_program_label) return link.library_program_label;
  const p = build?.found ? build.program : null;
  if (p && p.key === link.library_program_id && p.name) {
    return [p.name, p.version].filter(Boolean).join(" ");
  }
  return null;
}

/** The program's name and version from a host event payload ("" when it names none). */
function payloadLabel(payload: Record<string, unknown>): string {
  return [payload.program_name, payload.program_version]
    .filter((x) => typeof x === "string" && x)
    .join(" ");
}

function LibraryLink({ href, children }: { href: string; children?: ReactNode }) {
  if (!href) return null;
  return (
    <a
      href={href}
      target="_blank"
      rel="noopener noreferrer"
      className="inline-flex items-center gap-1 underline hover:text-foreground"
    >
      {children ?? "Open the library in a new tab"}
      <ExternalLink className="h-3 w-3" />
    </a>
  );
}

/** A fallback for a library that cannot send `link-program`: link by the program's key. */
function LinkByKey({ onLink }: { onLink: (key: string) => Promise<void> }) {
  const [value, setValue] = useState("");
  const [saving, setSaving] = useState(false);
  return (
    <details className="text-xs" data-testid="link-by-key">
      <summary className="cursor-pointer underline hover:text-foreground">Link by program key</summary>
      <div className="mt-2 flex max-w-md gap-2">
        <Input
          aria-label="Library program key"
          value={value}
          onChange={(e) => setValue(e.target.value)}
          placeholder="e.g. smallholder-seasonal-v07"
        />
        <Button
          onClick={async () => {
            setSaving(true);
            try {
              await onLink(value.trim());
            } finally {
              setSaving(false);
            }
          }}
          disabled={!value.trim() || saving}
        >
          {saving ? "Saving…" : "Link program"}
        </Button>
      </div>
    </details>
  );
}

function ProgramDesign({
  initial,
  workspaceSlug,
  oppSlug,
}: {
  initial: LibraryProgram;
  workspaceSlug: string;
  oppSlug: string;
}) {
  const navigate = useNavigate();
  const [link, setLink] = useState<LibraryProgram>(initial);
  const programId = link.library_program_id;
  // Choosing a program: the library's programs page. With no program linked
  // there is nothing else to show.
  const [choosing, setChoosing] = useState(!initial.library_program_id);
  // Bumped to mount the frame afresh (Change program, Keep). A link made from
  // inside the frame does NOT remount it: the library has already moved to
  // that program's builder, and a remount would reload every record.
  const [mountKey, setMountKey] = useState(0);
  const { build } = useLibraryBuild(workspaceSlug, oppSlug, null);
  const programLabel = linkedProgramLabel(link, build);
  const el = useRef<HTMLDivElement>(null);
  const [failed, setFailed] = useState<string | null>(null);
  const starting = useRef(false);
  // What the "Starting the build run" notice names; null when idle. The POST
  // takes 30–40 s (it writes the documents to Drive), so the person sees
  // that it is under way (ace-web#991).
  const [startingLabel, setStartingLabel] = useState<string | null>(null);
  const setStartingRef = useRef(setStartingLabel);
  setStartingRef.current = setStartingLabel;
  // The handler and the mount read the latest values without remounting the frame.
  const ctx = useRef({ workspaceSlug, oppSlug, canEdit: link.can_edit, navigate, setLink, setChoosing, choosing, programId });
  ctx.current = { workspaceSlug, oppSlug, canEdit: link.can_edit, navigate, setLink, setChoosing, choosing, programId };

  const saveLink = async (
    key: string | null,
    name?: string,
    version?: string,
  ): Promise<LibraryProgram | null> => {
    try {
      const next = await setLibraryProgram(ctx.current.workspaceSlug, ctx.current.oppSlug, key, name, version);
      ctx.current.setLink(next);
      ctx.current.setChoosing(false);
      return next;
    } catch (e) {
      toast.error((e as Error).message);
      return null;
    }
  };

  useEffect(() => {
    const base = link.canopy_base_url;
    if (!base) {
      setFailed("canopy is not configured for this ace-web.");
      return;
    }
    let handle: MountedApp | null = null;
    let cancelled = false;
    setFailed(null);
    const c0 = ctx.current;
    const page = c0.choosing || !c0.programId ? "programs" : "program";
    const params: Record<string, string> = c0.choosing || !c0.programId
      ? { pick: "1", linked: c0.programId ?? "" }
      : { program: c0.programId, linked: c0.programId };

    const onEvent = async (event: CanopyAppEvent) => {
      const payload =
        event.payload && typeof event.payload === "object"
          ? (event.payload as Record<string, unknown>)
          : {};
      if (event.name === "link-program") {
        if (!ctx.current.canEdit) {
          toast.error("Your role in this workspace cannot change the opp's program.");
          return;
        }
        const key = typeof payload.program_id === "string" ? payload.program_id.trim() : "";
        if (!key) return;
        await saveLink(
          key,
          typeof payload.program_name === "string" ? payload.program_name : "",
          typeof payload.program_version === "string" ? payload.program_version : "",
        );
        return;
      }
      if (event.name !== "start-run") return;
      if (!ctx.current.canEdit) {
        toast.error("Your role in this workspace cannot start runs.");
        return;
      }
      if (starting.current) return;
      const label = payloadLabel(payload) || String(payload.program_id ?? "the library program");
      await send(payload, label, false);
    };

    const send = async (payload: Record<string, unknown>, label: string, force: boolean) => {
      const c = ctx.current;
      if (starting.current) return;
      starting.current = true;
      setStartingRef.current(label);
      try {
        const result = await startLibraryRun(
          c.workspaceSlug, c.oppSlug, payload, newIdempotencyKey(), force,
        );
        dropLibraryBuildCache();
        rememberLibraryRun(c.workspaceSlug, c.oppSlug, {
          sessionId: result.session_id, label, startedAt: new Date().toISOString(),
        });
        toast.success("Build run started. ACE is setting it up; it appears in the Runs list in a few minutes.");
        c.navigate(result.run_url);
      } catch (e) {
        if (e instanceof LibraryRunRefused && e.code === "run_recently_started") {
          // Ask before a second run replaces the first one's inputs.
          toast.warning(e.message, {
            duration: 30_000,
            action: { label: "Start another", onClick: () => void send(payload, label, true) },
            cancel: { label: "Keep the first", onClick: () => {} },
          });
        } else {
          toast.error((e as Error).message);
        }
      } finally {
        starting.current = false;
        setStartingRef.current(null);
      }
    };

    loadCanopyEmbed(absoluteBase(base))
      .then((canopy) => {
        if (cancelled || !el.current) return;
        handle = canopy.mountApp({
          el: el.current,
          baseUrl: absoluteBase(base),
          app: link.canopy_app,
          tokenUrl: canopyTokenUrl(),
          workspace: link.canopy_workspace,
          appKey: link.app_key,
          page,
          params,
          // Fill the tab and scroll inside the frame: with "auto" the frame grew to the
          // library's full height, so its sticky header (the Design | Documents switch),
          // phase list and Review and Build rail scrolled out of view with everything else.
          height: "100%",
          onEvent,
          csrfToken: getCsrfToken,
        });
      })
      .catch((e: Error) => {
        if (!cancelled) setFailed(e.message);
      });

    return () => {
      cancelled = true;
      handle?.destroy();
    };
    // The frame is mounted once per mountKey: a link made inside it must not reload it.
  }, [link.canopy_base_url, link.canopy_app, link.canopy_workspace, link.app_key, mountKey]);

  const changeProgram = () => {
    setChoosing(true);
    setMountKey((k) => k + 1);
  };
  const keepProgram = () => {
    setChoosing(false);
    setMountKey((k) => k + 1);
  };

  return (
    <div className="relative flex min-h-0 flex-1 flex-col" data-testid="program-design">
      <div className="flex flex-wrap items-center gap-x-4 gap-y-1 border-b border-border px-6 py-2 text-xs text-muted-foreground">
        {choosing ? (
          <span data-testid="linked-program">
            <span className="font-medium text-foreground">Choose this opportunity&apos;s program.</span>{" "}
            Use one from the library below, or create a new one there.
          </span>
        ) : programLabel ? (
          <span data-testid="linked-program">
            Program{" "}
            <span className="font-medium text-foreground" title={`Library key: ${programId}`}>
              {programLabel}
            </span>
          </span>
        ) : (
          <span data-testid="linked-program" title={`Library key: ${programId}`}>
            This opportunity&apos;s program is shown below
          </span>
        )}
        <LibraryLink href={link.library_url} />
        {link.can_edit && !choosing && (
          <button type="button" className="ml-auto underline hover:text-foreground" onClick={changeProgram}>
            Change program
          </button>
        )}
        {choosing && programId && (
          <button type="button" className="ml-auto underline hover:text-foreground" onClick={keepProgram}>
            Keep {programLabel ?? "the current program"}
          </button>
        )}
        {choosing && !link.can_edit && (
          <span className="ml-auto">Your role in this workspace cannot link a program.</span>
        )}
      </div>
      {choosing && link.can_edit && (
        <div className="border-b border-border px-6 py-2 text-muted-foreground" data-testid="program-picker">
          <LinkByKey onLink={async (key) => { await saveLink(key); setMountKey((k) => k + 1); }} />
        </div>
      )}
      {!choosing && <BuiltFromStrip workspaceSlug={workspaceSlug} oppSlug={oppSlug} programId={programId} />}
      {startingLabel && (
        // Over the frame, not above it: the page must not jump while the run starts.
        <div
          className="absolute inset-x-6 top-14 z-20 flex items-center gap-3 rounded-md border border-border bg-background/95 px-4 py-3 text-sm shadow-lg backdrop-blur"
          role="status"
          aria-live="polite"
          data-testid="run-starting"
        >
          <span
            className="h-4 w-4 shrink-0 animate-spin rounded-full border-2 border-primary border-t-transparent"
            aria-hidden="true"
          />
          <span>
            <span className="font-medium">Starting the build run for {startingLabel}…</span>{" "}
            <span className="text-muted-foreground">
              ACE is copying the program&apos;s documents into this opp. This takes about half a
              minute; the Runs tab opens when it is done.
            </span>
          </span>
        </div>
      )}
      {failed && (
        <div className="m-6 rounded border border-border bg-muted/40 p-4 text-sm" role="alert">
          <p className="font-medium">The program library could not be shown here.</p>
          <p className="mt-1 text-muted-foreground">
            canopy&apos;s app embed did not load ({failed}). You can still open the library
            directly.
          </p>
          <p className="mt-2">
            <LibraryLink href={link.library_url} />
          </p>
        </div>
      )}
      <div ref={el} className="min-h-0 flex-1 overflow-y-auto" data-testid="program-frame" />
    </div>
  );
}
