import { useEffect, useRef, useState } from "react";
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
 * The opp's "Program design" tab: the PovGrad content library's `program`
 * page, framed from canopy (workspace `connect`, app `povgrad-library`).
 * Pressing **Start a build run** there emits a `start-run` host event, which
 * this tab forwards to `POST …/opps/<slug>/actions/run`.
 *
 * The first time, the opp has no library program: the tab asks for one (v1: a
 * record id, with a link to browse the library on canopy).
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
  const { link } = state;
  const onLinked = (next: LibraryProgram) => setState({ kind: "loaded", link: next });

  if (!link.library_program_id) {
    return (
      <ProgramPicker
        link={link}
        workspaceSlug={workspaceSlug}
        oppSlug={oppSlug}
        onLinked={onLinked}
      />
    );
  }
  return (
    <FramedProgram
      link={link}
      programId={link.library_program_id}
      workspaceSlug={workspaceSlug}
      oppSlug={oppSlug}
      onLinked={onLinked}
    />
  );
}

/**
 * What a person reads for the linked program: its name and version
 * ("Smallholder Seasonal v0.7"), never the key. The server keeps the name from
 * the start-run payload; for an opp linked before that, the latest build's
 * program file names it when it is the same program. Null when neither does.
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

function LibraryLink({ href }: { href: string }) {
  if (!href) return null;
  return (
    <a
      href={href}
      target="_blank"
      rel="noopener noreferrer"
      className="inline-flex items-center gap-1 underline hover:text-foreground"
    >
      Open the program library on canopy
      <ExternalLink className="h-3 w-3" />
    </a>
  );
}

function ProgramPicker({
  link,
  workspaceSlug,
  oppSlug,
  onLinked,
}: {
  link: LibraryProgram;
  workspaceSlug: string;
  oppSlug: string;
  onLinked: (l: LibraryProgram) => void;
}) {
  const [value, setValue] = useState("");
  const [saving, setSaving] = useState(false);

  const save = async () => {
    setSaving(true);
    try {
      onLinked(await setLibraryProgram(workspaceSlug, oppSlug, value.trim()));
    } catch (e) {
      toast.error((e as Error).message);
      setSaving(false);
    }
  };

  return (
    <div className="mx-auto flex max-w-xl flex-col gap-4 p-6 text-sm" data-testid="program-picker">
      <h2 className="text-base font-semibold">Choose this opp's program</h2>
      <p className="text-muted-foreground">
        This opp is not linked to a program in the PovGrad content library yet. Find the
        program in the library, copy its record id, and paste it here.
      </p>
      <p className="text-muted-foreground">
        <LibraryLink href={link.library_url} />
      </p>
      {link.can_edit ? (
        <div className="flex gap-2">
          <Input
            aria-label="Library program id"
            value={value}
            onChange={(e) => setValue(e.target.value)}
            placeholder="Program record id"
          />
          <Button onClick={save} disabled={!value.trim() || saving}>
            {saving ? "Saving…" : "Link program"}
          </Button>
        </div>
      ) : (
        <p className="text-muted-foreground">Your role in this workspace cannot link a program.</p>
      )}
    </div>
  );
}

function FramedProgram({
  link,
  programId,
  workspaceSlug,
  oppSlug,
  onLinked,
}: {
  link: LibraryProgram;
  programId: string;
  workspaceSlug: string;
  oppSlug: string;
  onLinked: (l: LibraryProgram) => void;
}) {
  const navigate = useNavigate();
  const { build } = useLibraryBuild(workspaceSlug, oppSlug, null);
  const programLabel = linkedProgramLabel(link, build);
  const el = useRef<HTMLDivElement>(null);
  const [failed, setFailed] = useState<string | null>(null);
  const starting = useRef(false);
  // What the "Starting the build run" banner names; null when idle. The POST
  // takes 30–40 s (it writes the documents to Drive), so the person sees
  // that it is under way (ace-web#991).
  const [startingLabel, setStartingLabel] = useState<string | null>(null);
  const setStartingRef = useRef(setStartingLabel);
  setStartingRef.current = setStartingLabel;
  // The handler reads the latest props without remounting the frame.
  const ctx = useRef({ workspaceSlug, oppSlug, canEdit: link.can_edit, navigate });
  ctx.current = { workspaceSlug, oppSlug, canEdit: link.can_edit, navigate };

  useEffect(() => {
    const base = link.canopy_base_url;
    if (!base) {
      setFailed("canopy is not configured for this ace-web.");
      return;
    }
    let handle: MountedApp | null = null;
    let cancelled = false;
    setFailed(null);

    const onEvent = async (event: CanopyAppEvent) => {
      if (event.name !== "start-run") return;
      const c = ctx.current;
      if (!c.canEdit) {
        toast.error("Your role in this workspace cannot start runs.");
        return;
      }
      if (starting.current) return;
      const payload =
        event.payload && typeof event.payload === "object"
          ? (event.payload as Record<string, unknown>)
          : {};
      const label =
        [payload.program_name, payload.program_version].filter((x) => typeof x === "string" && x).join(" ") ||
        String(payload.program_id ?? "the library program");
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
          page: "program",
          params: { program: programId },
          height: "auto",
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
  }, [link.canopy_base_url, link.canopy_app, link.canopy_workspace, link.app_key, programId]);

  const unlink = async () => {
    try {
      onLinked(await setLibraryProgram(workspaceSlug, oppSlug, null));
    } catch (e) {
      toast.error((e as Error).message);
    }
  };

  return (
    <div className="flex min-h-0 flex-1 flex-col" data-testid="program-design">
      <div className="flex items-center gap-4 border-b border-border px-6 py-2 text-xs text-muted-foreground">
        {programLabel ? (
          <span data-testid="linked-program">
            Library program{" "}
            <span className="font-medium text-foreground" title={`Library key: ${programId}`}>
              {programLabel}
            </span>
          </span>
        ) : (
          <span data-testid="linked-program">
            Library program <code className="font-mono">{programId}</code>
          </span>
        )}
        <LibraryLink href={link.library_url} />
        {link.can_edit && (
          <button type="button" className="ml-auto underline hover:text-foreground" onClick={unlink}>
            Change program
          </button>
        )}
      </div>
      <BuiltFromStrip workspaceSlug={workspaceSlug} oppSlug={oppSlug} />
      {startingLabel && (
        <div
          className="flex items-center gap-3 border-b border-border bg-primary/10 px-6 py-3 text-sm"
          role="status"
          aria-live="polite"
          data-testid="run-starting"
        >
          <span
            className="h-4 w-4 animate-spin rounded-full border-2 border-primary border-t-transparent"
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
            canopy's app embed did not load ({failed}). You can still open the program on
            canopy directly.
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
