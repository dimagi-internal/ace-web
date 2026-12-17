import { test, expect, type Page } from "@playwright/test";
import fs from "fs";
import path from "path";
import { fileURLToPath } from "url";

import { getCsrfToken, newAuthedContext } from "../helpers/auth";

/**
 * The Program design tab end to end: the PovGrad content library's page
 * (canopy's app embed, STUBBED here) emits `start-run`; ace-web writes the
 * library's documents into the opp's Drive inputs and starts `/ace:run`; the
 * new run shows on the Runs tab; and the run's "Built from" tab and the
 * Program design tab's "Last build started from" strip read the program back.
 *
 * Drive and the run dispatch are the e2e server's in-memory fakes
 * (apps/opps/e2e_fakes.py, installed by config/asgi_e2e.py): the fake
 * dispatch does what ACE does first — creates runs/<YYYYMMDD-HHMM>/.
 */

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const PROGRAM_JSON = fs.readFileSync(
  path.resolve(
    __dirname,
    "../../apps/opps/tests/fixtures/library/smallholder-seasonal-v07.program.json",
  ),
  "utf-8",
);

const WS = "dimagi-team";
const OPP = "povgrad-e2e"; // apps/opps/e2e_fakes.py E2E_OPP
const PROGRAM_ID = "smallholder-seasonal-v07";

const START_RUN_PAYLOAD = {
  program_id: PROGRAM_ID,
  program_name: "Smallholder Seasonal",
  program_version: "v0.7",
  library_version: "2.2.1",
  documents: [
    {
      kind: "pdd",
      title: "Smallholder Seasonal v0.7 PDD",
      markdown: "# Smallholder Seasonal\n\nA graduation program for smallholder farmers.",
    },
    {
      kind: "program-json",
      title: "Smallholder Seasonal v0.7 program.json",
      markdown: PROGRAM_JSON,
    },
  ],
};

/** A stand-in for canopy's `/embed/app.js`: `canopy.mountApp` renders the
 *  library page as one button that emits `start-run`, and records the
 *  options it was mounted with. */
function embedStub(payload: unknown): string {
  return `
    window.canopy = window.canopy || {};
    window.__mounts = [];
    window.canopy.mountApp = function (opts) {
      window.__mounts.push({ app: opts.app, workspace: opts.workspace, appKey: opts.appKey,
                             page: opts.page, params: opts.params });
      var btn = document.createElement("button");
      btn.type = "button";
      btn.textContent = "Start a build run";
      btn.setAttribute("data-testid", "stub-start-run");
      btn.onclick = function () {
        opts.onEvent({ name: "start-run", page: "program", payload: ${JSON.stringify(payload)} });
      };
      opts.el.appendChild(btn);
      return { setParams: function () {}, destroy: function () { btn.remove(); } };
    };
  `;
}

async function linkProgram(page: Page, programId: string | null) {
  const csrf = await getCsrfToken(page.context());
  const r = await page.request.put(`/ace/api/w/${WS}/opps/${OPP}/library-program`, {
    data: { library_program_id: programId },
    headers: { "X-CSRFToken": csrf },
  });
  expect(r.status(), await r.text()).toBe(200);
}

test.describe("Program design → start run → Built from", () => {
  test("a library start-run writes inputs, starts a run, and the run shows what it was built from", async ({
    browser,
  }) => {
    const { page, context } = await newAuthedContext(
      browser,
      "program-design-e2e@dimagi.com",
      "Program Design E2E",
    );
    await page.route("**/embed/app.js", (route) =>
      route.fulfill({ contentType: "application/javascript", body: embedStub(START_RUN_PAYLOAD) }),
    );

    // Before any build: no strip, no Built-from answer.
    await linkProgram(page, PROGRAM_ID);
    const before = await page.request.get(`/ace/api/w/${WS}/opps/${OPP}/library-build`);
    expect((await before.json()).found).toBe(false);

    await page.goto(`/ace/w/${WS}/opps/${OPP}?view=design`);
    await expect(page.getByTestId("program-design")).toBeVisible();
    // Linked by key alone, before any build: ace-web knows no name, and never shows the key.
    await expect(page.getByTestId("linked-program")).toHaveText("This opportunity's program is shown below");
    await expect(page.getByTestId("built-from-strip")).toHaveCount(0);

    // The library page was framed with the contract's arguments.
    const button = page.getByTestId("stub-start-run");
    await expect(button).toBeVisible();
    const mounts = await page.evaluate(() => (window as unknown as { __mounts: unknown[] }).__mounts);
    expect(mounts).toEqual([
      {
        app: "ace-web",
        workspace: "connect",
        appKey: "povgrad-library",
        page: "program",
        params: { program: PROGRAM_ID, linked: PROGRAM_ID },
      },
    ]);

    // Press "Start a build run" in the (stubbed) library.
    const [request, response] = await Promise.all([
      page.waitForRequest((r) => r.url().endsWith(`/opps/${OPP}/actions/run`) && r.method() === "POST"),
      page.waitForResponse((r) => r.url().endsWith(`/opps/${OPP}/actions/run`)),
      button.click(),
    ]);
    const sent = request.postDataJSON() as Record<string, unknown>;
    expect(sent).toMatchObject(START_RUN_PAYLOAD);
    expect(typeof sent.idempotency_key).toBe("string");
    expect((sent.idempotency_key as string).length).toBeGreaterThan(8);
    expect(response.status()).toBe(202);
    const started = await response.json();
    expect(started.run_url).toBe(`/w/${WS}/opps/${OPP}?view=runs`);
    expect(started.documents.map((d: { kind: string }) => d.kind)).toEqual(["pdd", "program-json"]);

    // The page goes to the Runs view and says the run started.
    await expect(page).toHaveURL(new RegExp(`/ace/w/${WS}/opps/${OPP}\\?view=runs`));
    await expect(page.getByText(/Build run started/)).toBeVisible();

    // ACE (the fake dispatch) created the run folder: it is on the Runs tab.
    await page.reload();
    // The newest run on the tab is the one this start created.
    const runLinks = page.getByTitle(/^\d{8}-\d{4}$/);
    await expect(runLinks.first()).toBeVisible();
    // Once the run is in the list, the "Build run starting" row is gone.
    await expect(page.getByTestId("pending-run")).toHaveCount(0);
    const runId = await runLinks.evaluateAll(
      (els) => els.map((e) => e.getAttribute("title") ?? "").sort().pop() ?? "",
    );

    // The run page offers "Built from" and shows the program the run was given.
    await page.goto(`/ace/w/${WS}/opps/${OPP}?run_id=${runId}`);
    await page.getByRole("button", { name: "Built from" }).click();
    const panel = page.getByTestId("built-from-panel");
    await expect(panel.getByRole("heading", { level: 2 })).toHaveText("Smallholder Seasonal v0.7");
    await expect(panel).toContainText("Library 2.2.1");
    await expect(panel).toContainText("Replaces Smallholder Seasonal v0.6");
    await expect(panel.getByTestId("built-from-counts")).toContainText("16 of 17");
    await expect(panel.getByTestId("built-from-library-link")).toHaveAttribute(
      "href",
      `https://canopy.e2e.test/w/connect/apps/povgrad-library/program?program=${PROGRAM_ID}`,
    );
    const find = panel.getByTestId("built-from-phase-find");
    await expect(find).toContainText("Community entry");
    await expect(find).toContainText("Markets and services walk");
    await expect(panel.getByTestId("built-from-phase-support")).toContainText("Not used");

    // The Program design tab now carries the latest build input, expandable.
    await page.getByRole("button", { name: "Program design" }).click();
    // The start-run named the program: the tab shows its name, not the key.
    const linked = page.getByTestId("linked-program");
    await expect(linked).toHaveText("Program Smallholder Seasonal v0.7");
    await expect(linked.getByTitle(`Library key: ${PROGRAM_ID}`)).toBeVisible();
    const link = await page.request.get(`/ace/api/w/${WS}/opps/${OPP}/library-program`);
    expect(await link.json()).toMatchObject({
      library_program_id: PROGRAM_ID,
      library_program_label: "Smallholder Seasonal v0.7",
    });
    const strip = page.getByTestId("built-from-strip");
    await expect(strip).toContainText("Last build started from:");
    await expect(strip).toContainText("Smallholder Seasonal v0.7 · library 2.2.1");
    await strip.getByRole("button").first().click();
    await expect(strip.getByTestId("built-from-panel")).toBeVisible();

    // A run id from before the library existed has no Built-from answer.
    const old = await page.request.get(
      `/ace/api/w/${WS}/opps/${OPP}/library-build?run_id=20261001-1929`,
    );
    expect(await old.json()).toMatchObject({
      found: false,
      reason: "This run was not built from a program in the content library.",
    });

    await linkProgram(page, null);
    await context.close();
  });
});
