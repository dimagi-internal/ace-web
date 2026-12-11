/**
 * Pure helpers that say, in one plain line, what a captured screen is and when
 * it was captured. A reviewer was once misled by a browser page at phone width
 * captioned as a phone, and by screens captured today shown under simulated
 * days with nothing saying when they were taken; these lines are the fix.
 */
import type { SimulationPanel } from "@/api/simulations";

/** A real date, date only: "10 Dec 2026". An unparseable value is shown as written. */
export function captureDate(value: string | null | undefined): string {
  if (!value) return "";
  const d = new Date(value);
  if (Number.isNaN(d.getTime())) return value;
  return d.toLocaleDateString("en-GB", { day: "numeric", month: "short", year: "numeric", timeZone: "UTC" });
}

/**
 * "Connect Web in a browser, signed in as ACE Test 5 · captured 10 Dec 2026".
 * Only what was recorded is said; with nothing but a capture time it is
 * "Captured 10 Dec 2026", and with nothing at all it is "".
 */
export function panelCaptureLine(panel: Pick<SimulationPanel, "captured_at" | "shown_on" | "screen" | "signed_in_as">): string {
  const screen = panel.screen?.trim() || "";
  let what = "";
  if (panel.shown_on === "browser") what = `${screen || "A web page"} in a browser`;
  else if (panel.shown_on === "device") what = `${screen || "The app"} on a phone`;
  else what = screen;
  const who = panel.signed_in_as?.trim();
  if (who) what = what ? `${what}, signed in as ${who}` : `Signed in as ${who}`;
  const when = captureDate(panel.captured_at);
  if (!when) return what;
  return what ? `${what} · captured ${when}` : `Captured ${when}`;
}
