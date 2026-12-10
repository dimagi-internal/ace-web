import { afterEach, describe, expect, it } from "vitest";

import { _resetCanopyEmbedForTests, embedScriptUrl, loadCanopyEmbed } from "./embedApp";

afterEach(() => {
  _resetCanopyEmbedForTests();
  delete window.canopy;
  document.head.querySelectorAll("script").forEach((s) => s.remove());
});

describe("loadCanopyEmbed", () => {
  it("builds the loader URL from the canopy base", () => {
    expect(embedScriptUrl("https://canopy.dimagi.com/")).toBe(
      "https://canopy.dimagi.com/embed/app.js",
    );
  });

  it("injects the loader once and resolves with window.canopy", async () => {
    const a = loadCanopyEmbed("https://c.example");
    const b = loadCanopyEmbed("https://c.example");
    const scripts = document.head.querySelectorAll('script[src="https://c.example/embed/app.js"]');
    expect(scripts.length).toBe(1);
    const mountApp = () => ({ setParams() {}, destroy() {} });
    window.canopy = { mountApp };
    scripts[0].dispatchEvent(new Event("load"));
    expect((await a).mountApp).toBe(mountApp);
    expect(await b).toBe(await a);
  });

  it("rejects when the script fails, and retries on the next call", async () => {
    const p = loadCanopyEmbed("https://c.example");
    document.head.querySelector("script")!.dispatchEvent(new Event("error"));
    await expect(p).rejects.toThrow(/could not be loaded/);
    expect(document.head.querySelectorAll("script").length).toBe(0);
    loadCanopyEmbed("https://c.example").catch(() => {});
    expect(document.head.querySelectorAll("script").length).toBe(1);
  });

  it("rejects when the script loads without defining mountApp", async () => {
    const p = loadCanopyEmbed("https://c.example");
    document.head.querySelector("script")!.dispatchEvent(new Event("load"));
    await expect(p).rejects.toThrow(/did not define canopy.mountApp/);
  });
});
