import { beforeEach, describe, expect, it, vi } from "vitest";

const GET = vi.fn();
vi.mock("../apiClient", () => ({ apiClient: { GET: (...a: unknown[]) => GET(...a) } }));

const { dropLibraryBuildCache, formatBuildDate, getLibraryBuild, getLibraryBuildCached } =
  await import("../libraryBuild");

const ok = (data: unknown) => ({ data, response: { ok: true, status: 200 } });

describe("libraryBuild API", () => {
  beforeEach(() => {
    GET.mockReset();
    dropLibraryBuildCache();
  });

  it("asks for the opp's current build without a run id", async () => {
    GET.mockResolvedValue(ok({ found: false, reason: "none yet" }));
    const out = await getLibraryBuild("dimagi-team", "trickleup-povgrad");
    expect(out).toMatchObject({ found: false, reason: "none yet" });
    expect(GET).toHaveBeenCalledWith("/api/w/{workspace_slug}/opps/{slug}/library-build", {
      params: { path: { workspace_slug: "dimagi-team", slug: "trickleup-povgrad" }, query: {} },
    });
  });

  it("passes the run id as a query parameter", async () => {
    GET.mockResolvedValue(ok({ found: true }));
    await getLibraryBuild("ws", "opp", "20261214-1730");
    expect(GET.mock.calls[0][1].params.query).toEqual({ run_id: "20261214-1730" });
  });

  it("throws a plain sentence on a failed response", async () => {
    GET.mockResolvedValue({ data: undefined, error: { title: "Not found" },
                            response: { ok: false, status: 404 } });
    await expect(getLibraryBuild("ws", "opp")).rejects.toThrow(/built from/);
  });

  it("shares one request per run and refetches after the cache is dropped", async () => {
    GET.mockImplementation(() => Promise.resolve(ok({ found: true })));
    await Promise.all([
      getLibraryBuildCached("ws", "opp", "r1"),
      getLibraryBuildCached("ws", "opp", "r1"),
    ]);
    expect(GET).toHaveBeenCalledTimes(1);
    await getLibraryBuildCached("ws", "opp", "r2");
    expect(GET).toHaveBeenCalledTimes(2);
    dropLibraryBuildCache();
    await getLibraryBuildCached("ws", "opp", "r1");
    expect(GET).toHaveBeenCalledTimes(3);
  });

  it("forgets a failed request so the next view retries", async () => {
    GET.mockRejectedValueOnce(new Error("network"));
    await expect(getLibraryBuildCached("ws", "opp", "r1")).rejects.toThrow();
    GET.mockResolvedValue(ok({ found: true }));
    await expect(getLibraryBuildCached("ws", "opp", "r1")).resolves.toEqual({ found: true });
  });

  it("formats the build date in plain words", () => {
    expect(formatBuildDate("2026-12-14T17:29:26.000Z")).toBe("14 Dec 2026");
    expect(formatBuildDate("2026-12-14T17:29:26.000Z", true)).toBe("14 Dec");
    expect(formatBuildDate(null)).toBe("");
    expect(formatBuildDate("nope")).toBe("");
  });
});
