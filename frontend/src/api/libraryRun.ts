import { apiClient } from "./apiClient";

/**
 * The opp's link to the PovGrad content library (a canopy workspace app) and
 * the start-run action the library's `program` page triggers from the
 * Program design tab.
 *
 * Spec: ace docs/superpowers/specs/2026-12-10-povgrad-library-app-and-ace-web-embed.md § 4.
 */

/** `LibraryProgramOut` (apps/opps/schemas.py). The routes return a
 *  JsonResponse, so the schema is not in the generated OpenAPI types. */
export interface LibraryProgram {
  /** The program's key in the library (e.g. `smallholder-seasonal-v07`). */
  library_program_id: string | null;
  /** The program's name and version as the library names them; null until
   *  a start-run (or a read of the current build) has told ace-web. */
  library_program_name?: string | null;
  library_program_version?: string | null;
  /** `"<name> <version>"`, or null when the name is not known yet. */
  library_program_label?: string | null;
  canopy_base_url: string;
  canopy_app: string;
  canopy_workspace: string;
  app_key: string;
  library_url: string;
  can_edit: boolean;
}

/** `LibraryRunOut` (apps/opps/schemas.py). */
export interface LibraryRunResult {
  session_id: string;
  /** SPA path (router-relative) where the new run shows up. */
  run_url: string;
  documents: { kind: string; title: string; file_id: string }[];
  superseded_count: number;
}

/** A refusal from the server, carrying its plain-sentence title. */
export class LibraryRunRefused extends Error {
  constructor(
    message: string,
    public status: number,
    public code: string | null,
    public extras: Record<string, unknown> = {},
  ) {
    super(message);
    this.name = "LibraryRunRefused";
  }
}

function refusal(status: number, error: unknown, fallback: string): LibraryRunRefused {
  const body = (error ?? {}) as {
    title?: string;
    detail?: unknown;
    extras?: { code?: string } & Record<string, unknown>;
  };
  // 422s from Ninja carry the validation messages in `detail`.
  let message = body.title || fallback;
  if (status === 422 && Array.isArray(body.detail) && body.detail.length) {
    const first = body.detail[0] as { msg?: string };
    if (first?.msg) message = first.msg.replace(/^Value error, /, "");
  }
  return new LibraryRunRefused(message, status, body.extras?.code ?? null, body.extras ?? {});
}

export async function getLibraryProgram(
  workspaceSlug: string,
  slug: string,
): Promise<LibraryProgram> {
  const { data, error, response } = await apiClient.GET(
    "/api/w/{workspace_slug}/opps/{slug}/library-program",
    { params: { path: { workspace_slug: workspaceSlug, slug } } },
  );
  if (!response.ok || !data) {
    throw refusal(response.status, error, "Could not load this opp's library link.");
  }
  return data as LibraryProgram;
}

/**
 * Link the opp to a library program (`null` unlinks). `name` and `version`
 * are the program's as the library page names it (its `link-program` event),
 * so the tab shows "Smallholder Seasonal v0.7" at once; omitted, the server
 * keeps what it knows.
 */
export async function setLibraryProgram(
  workspaceSlug: string,
  slug: string,
  libraryProgramId: string | null,
  name?: string,
  version?: string,
): Promise<LibraryProgram> {
  const body: Record<string, unknown> = { library_program_id: libraryProgramId };
  if (name) {
    body.library_program_name = name;
    body.library_program_version = version ?? "";
  }
  const { data, error, response } = await apiClient.PUT(
    "/api/w/{workspace_slug}/opps/{slug}/library-program",
    {
      params: { path: { workspace_slug: workspaceSlug, slug } },
      body: body as never,
    },
  );
  if (!response.ok || !data) {
    throw refusal(response.status, error, "Could not save the library program.");
  }
  return data as LibraryProgram;
}

/**
 * Forward the library page's `start-run` payload. The host event carries no
 * authority; the server re-checks who may run the opp and which program it
 * is linked to. `idempotencyKey` is minted per click so a double delivery
 * starts one run. The server also refuses (`run_recently_started`) a second
 * start on the opp within 30 minutes; `force` sends the person's "start
 * another anyway" (ace-web#991).
 */
export async function startLibraryRun(
  workspaceSlug: string,
  slug: string,
  payload: Record<string, unknown>,
  idempotencyKey: string,
  force = false,
): Promise<LibraryRunResult> {
  const { data, error, response } = await apiClient.POST(
    "/api/w/{workspace_slug}/opps/{slug}/actions/run",
    {
      params: { path: { workspace_slug: workspaceSlug, slug } },
      // The payload is the canopy page's, forwarded as-is; the server
      // validates it (and ignores fields it does not know).
      body: { ...payload, idempotency_key: idempotencyKey, ...(force ? { force: true } : {}) } as never,
    },
  );
  if (!response.ok || !data) {
    throw refusal(response.status, error, "The run could not be started.");
  }
  return data as LibraryRunResult;
}
