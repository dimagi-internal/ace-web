import { describe, expect, it } from "vitest";

import { captureDate, panelCaptureLine } from "../capture";

const base = { captured_at: "", shown_on: null, screen: null, signed_in_as: null };

describe("panelCaptureLine", () => {
  it("says what the screen is, who it was signed in as and when it was captured", () => {
    expect(panelCaptureLine({
      ...base, shown_on: "browser", screen: "Connect Web", signed_in_as: "ACE Test 5",
      captured_at: "2026-12-10T09:00:00Z",
    })).toBe("Connect Web in a browser, signed in as ACE Test 5 · captured 10 Dec 2026");
    expect(panelCaptureLine({ ...base, shown_on: "device", screen: "Connect" }))
      .toBe("Connect on a phone");
    expect(panelCaptureLine({ ...base, shown_on: "browser" })).toBe("A web page in a browser");
  });

  it("still says when, with nothing else recorded, and nothing with nothing recorded", () => {
    expect(panelCaptureLine({ ...base, captured_at: "2026-12-10T09:00:00Z" })).toBe("Captured 10 Dec 2026");
    expect(panelCaptureLine(base)).toBe("");
  });

  it("shows an unparseable date as written", () => {
    expect(captureDate("last Tuesday")).toBe("last Tuesday");
  });
});
