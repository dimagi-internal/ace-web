/**
 * Load canopy's app-page embed loader (`<canopy>/embed/app.js`) and frame a
 * canopy workspace-app page with it.
 *
 * The contract is canopy's (ace docs/superpowers/specs/2026-12-10-povgrad-library-
 * app-and-ace-web-embed.md § 1–2): the loader defines `window.canopy.mountApp`,
 * which frames `/embed/app?…` in `el`, hands the frame a token minted at
 * `tokenUrl` (by postMessage, never in the URL), and calls `onEvent` for each
 * host event the page emits. Host events carry no authority: whatever a
 * handler does, the server re-checks.
 */

export interface CanopyAppEvent {
  name: string;
  payload: unknown;
  page?: string;
  record?: unknown;
}

export interface MountAppOptions {
  el: HTMLElement;
  baseUrl: string;
  app: string;
  tokenUrl: string;
  workspace: string;
  appKey: string;
  page: string;
  params?: Record<string, string>;
  height?: string;
  onEvent?: (event: CanopyAppEvent) => void;
  /** Not in the § 1 contract: ace-web's CSRF cookie is `csrftoken_ace`, not
   *  Django's default, so the loader's token POST needs the value handed to it
   *  (the chat widget's `mint.ts` takes the same option). A loader that does
   *  not know it ignores it. */
  csrfToken?: () => string;
}

export interface MountedApp {
  setParams(params: Record<string, string>): void;
  destroy(): void;
}

export interface CanopyEmbedGlobal {
  mountApp(options: MountAppOptions): MountedApp;
}

declare global {
  interface Window {
    canopy?: Partial<CanopyEmbedGlobal> & Record<string, unknown>;
  }
}

const LOAD_TIMEOUT_MS = 15_000;
const loads = new Map<string, Promise<CanopyEmbedGlobal>>();

function loaded(): CanopyEmbedGlobal | null {
  const c = typeof window === "undefined" ? undefined : window.canopy;
  return c && typeof c.mountApp === "function" ? (c as CanopyEmbedGlobal) : null;
}

/** The loader URL for a canopy base (`https://canopy.dimagi.com`). */
export function embedScriptUrl(baseUrl: string): string {
  return `${baseUrl.replace(/\/$/, "")}/embed/app.js`;
}

/**
 * Inject `<base>/embed/app.js` once per base and resolve with `window.canopy`.
 * Rejects (and forgets the attempt, so a later mount retries) when the script
 * fails to load, does not define `mountApp`, or takes longer than 15 s.
 */
export function loadCanopyEmbed(baseUrl: string): Promise<CanopyEmbedGlobal> {
  const src = embedScriptUrl(baseUrl);
  const already = loaded();
  if (already) return Promise.resolve(already);
  const pending = loads.get(src);
  if (pending) return pending;

  const attempt = new Promise<CanopyEmbedGlobal>((resolve, reject) => {
    const script = document.createElement("script");
    script.src = src;
    script.async = true;
    const timer = window.setTimeout(() => {
      reject(new Error(`canopy's embed loader did not load from ${src}`));
    }, LOAD_TIMEOUT_MS);
    script.onload = () => {
      window.clearTimeout(timer);
      const g = loaded();
      if (g) resolve(g);
      else reject(new Error(`${src} loaded but did not define canopy.mountApp`));
    };
    script.onerror = () => {
      window.clearTimeout(timer);
      reject(new Error(`canopy's embed loader could not be loaded from ${src}`));
    };
    document.head.appendChild(script);
  });
  attempt.catch(() => {
    loads.delete(src);
    document.querySelectorAll(`script[src="${src}"]`).forEach((s) => s.remove());
  });
  loads.set(src, attempt);
  return attempt;
}

/** Test seam: forget cached loads. */
export function _resetCanopyEmbedForTests(): void {
  loads.clear();
}
