import { beforeEach, describe, expect, it, vi } from "vitest";

const POST = vi.fn();
vi.mock("../apiClient", () => ({ apiClient: { POST: (...a: unknown[]) => POST(...a) } }));

const { createOpp } = await import("../opps");

describe("createOpp", () => {
  beforeEach(() => POST.mockReset());

  it("sends `title`, the field OppCreateIn requires (it sent `display_name`: a 422)", async () => {
    POST.mockResolvedValue({ data: { slug: "new-opp" }, response: { ok: true, status: 201 } });
    await createOpp("ws1", { slug: "new-opp", title: "New Opp", idea: "x", mode: "review" });
    const body = POST.mock.calls[0][1].body as Record<string, unknown>;
    expect(body.title).toBe("New Opp");
    expect(body).not.toHaveProperty("display_name");
  });
});
