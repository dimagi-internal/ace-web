import { describe, it, expect } from "vitest";
import { readFileSync } from "node:fs";
import { join, dirname } from "node:path";
import { fileURLToPath } from "node:url";
import type { paths } from "../canopy-generated";

const here = dirname(fileURLToPath(import.meta.url));
const SCRIPT = join(here, "..", "..", "..", "scripts", "gen-canopy-contract.mjs");
const GENERATED = join(here, "..", "canopy-generated.ts");

/** `CONSUMED` from the generator, as `["get", "/api/..."]` pairs. */
function consumed(): [string, string][] {
  const src = readFileSync(SCRIPT, "utf8");
  const block = src.slice(src.indexOf("const CONSUMED = ["), src.indexOf("const DEFAULT_URL"));
  return [...block.matchAll(/\['(get|post|put|patch|delete)', '([^']+)'\]/g)].map(
    (m) => [m[1], m[2]],
  );
}

/** The path keys of the committed `paths` interface. */
function generatedPathKeys(): string[] {
  const src = readFileSync(GENERATED, "utf8");
  const block = src.slice(
    src.indexOf("export interface paths {"),
    src.indexOf("export type webhooks"),
  );
  return [...block.matchAll(/^ {4}readonly "([^"]+)": \{/gm)].map((m) => m[1]);
}

describe("canopy contract (generated from canopy's OpenAPI schema)", () => {
  it("CONSUMED paths are base-relative `/api/...` — the suffix api.ts appends to base_url", () => {
    // canopy's served schema keys its paths at the host root. A deploy prefix
    // (the old `/canopy` script name) belongs in `CanopyStatus.base_url`; in
    // CONSUMED it makes every lookup miss and the daily drift job fail.
    const ops = consumed();
    expect(ops.length).toBeGreaterThan(0);
    for (const [, path] of ops) {
      expect(path, `${path} must start with /api/`).toMatch(/^\/api\//);
    }
  });

  it("the committed file is keyed on exactly the CONSUMED paths", () => {
    const want = [...new Set(consumed().map(([, p]) => p))].sort();
    expect(generatedPathKeys().sort()).toEqual(want);
  });

  it("types are indexable by the paths api.ts calls (compile-time conformance)", () => {
    // If these stop compiling, the committed contract no longer uses the path
    // keys ace-web calls — regenerate with `npm run gen:canopy-api`.
    type List = paths["/api/canopy-sessions/"]["get"];
    type Events = paths["/api/harness/turns/{turn_id}/events"]["get"];
    type ContactSend = paths["/api/contact/sessions/{session_id}/send"]["post"];
    const ok: [List | null, Events | null, ContactSend | null] = [null, null, null];
    expect(ok).toHaveLength(3);
  });
});
