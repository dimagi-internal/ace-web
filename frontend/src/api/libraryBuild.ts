import { apiClient } from "./apiClient";
import type { components } from "./generated";

/**
 * What a run was built from: the PovGrad content library program behind the
 * opp's inputs (`GET …/opps/<slug>/library-build`, apps/opps/library_build.py).
 *
 * Without a run id: the program in the opp's current inputs — what the latest
 * library build used and the next run reads. With one: the program written by
 * the time that run started. `found: false` carries a plain `reason`.
 */
export type LibraryBuild = components["schemas"]["LibraryBuildOut"];
export type LibraryBuildComponent = components["schemas"]["LibraryBuildComponentOut"];

export async function getLibraryBuild(
  workspaceSlug: string,
  slug: string,
  runId?: string | null,
): Promise<LibraryBuild> {
  const { data, response } = await apiClient.GET(
    "/api/w/{workspace_slug}/opps/{slug}/library-build",
    {
      params: {
        path: { workspace_slug: workspaceSlug, slug },
        query: runId ? { run_id: runId } : {},
      },
    },
  );
  if (!response.ok || !data) {
    throw new Error("Could not load what this run was built from.");
  }
  return data as LibraryBuild;
}

/** Cheap cache so the tab strip and the panel share one request per run. */
const inflight = new Map<string, Promise<LibraryBuild>>();

export function getLibraryBuildCached(
  workspaceSlug: string,
  slug: string,
  runId?: string | null,
): Promise<LibraryBuild> {
  const key = `${workspaceSlug}/${slug}/${runId ?? ""}`;
  const hit = inflight.get(key);
  if (hit) return hit;
  const p = getLibraryBuild(workspaceSlug, slug, runId);
  inflight.set(key, p);
  // Forget failures (a retry should refetch) and settle the entry after a
  // minute so a new build shows up without a reload of the whole app.
  p.catch(() => inflight.delete(key));
  setTimeout(() => inflight.delete(key), 60_000);
  return p;
}

/** Forget cached answers (after a new build starts; also the test seam). */
export function dropLibraryBuildCache(): void {
  inflight.clear();
}

/** "14 Dec 2026" (or "14 Dec" with `short`). */
export function formatBuildDate(iso: string | null | undefined, short = false): string {
  if (!iso) return "";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "";
  return d.toLocaleDateString("en-GB", {
    day: "numeric",
    month: "short",
    ...(short ? {} : { year: "numeric" }),
    timeZone: "UTC",
  });
}
