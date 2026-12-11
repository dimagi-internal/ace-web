import { useEffect, useRef, useState } from "react";
import { Share2 } from "lucide-react";

import { createShareLink, revokeShareLink } from "@/api/simulations";

export const SHARE_EXPLAINER =
  "Anyone with this link can view this simulation (screens and links; links into Labs/Connect still need their own access).";

/**
 * The members' Share control: an opt-in read-only link (off by default).
 * "Create read-only link" makes one; then the link, Copy, and "Turn off link".
 */
export function ShareControl({
  workspaceSlug,
  simId,
  opp,
  url,
  onChange,
}: {
  workspaceSlug: string;
  simId: string;
  opp: string;
  url: string | null;
  onChange: (url: string | null) => void;
}) {
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [copied, setCopied] = useState(false);
  const box = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    if (!open) return;
    const close = (e: MouseEvent) => {
      if (box.current && !box.current.contains(e.target as Node)) setOpen(false);
    };
    document.addEventListener("mousedown", close);
    return () => document.removeEventListener("mousedown", close);
  }, [open]);

  const run = async (fn: () => Promise<void>) => {
    setBusy(true);
    setError(null);
    try { await fn(); } catch (e) { setError(e instanceof Error ? e.message : String(e)); }
    finally { setBusy(false); }
  };

  const create = () => run(async () => onChange(await createShareLink(workspaceSlug, simId, opp)));
  const revoke = () => run(async () => { await revokeShareLink(workspaceSlug, simId, opp); onChange(null); });
  const copy = async () => {
    if (!url) return;
    try {
      await navigator.clipboard.writeText(url);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1500);
    } catch {
      setError("Couldn't copy: select the link and copy it.");
    }
  };

  return (
    <div className="relative" ref={box} data-testid="sim-share">
      <button type="button" onClick={() => setOpen((o) => !o)} aria-expanded={open}
        className="inline-flex items-center gap-1 rounded border border-border px-2 py-0.5 text-xs text-muted-foreground hover:text-foreground">
        <Share2 className="size-3" /> Share{url ? " · on" : ""}
      </button>
      {open && (
        <div role="dialog" aria-label="Share this simulation" data-testid="sim-share-panel"
          className="absolute right-0 z-20 mt-1 w-[min(22rem,90vw)] rounded-md border bg-popover p-3 text-xs text-popover-foreground shadow-md">
          <p className="text-muted-foreground">{SHARE_EXPLAINER}</p>
          {url ? (
            <>
              <input readOnly value={url} aria-label="Read-only link" data-testid="sim-share-url"
                onFocus={(e) => e.currentTarget.select()}
                className="mt-2 w-full rounded border bg-background px-2 py-1 font-mono text-[11px]" />
              <div className="mt-2 flex items-center gap-2">
                <button type="button" onClick={copy}
                  className="rounded bg-primary px-2 py-1 text-primary-foreground hover:opacity-90">
                  {copied ? "Copied" : "Copy"}
                </button>
                <button type="button" onClick={revoke} disabled={busy}
                  className="rounded border px-2 py-1 text-muted-foreground hover:text-foreground disabled:opacity-50">
                  Turn off link
                </button>
              </div>
            </>
          ) : (
            <button type="button" onClick={create} disabled={busy}
              className="mt-2 rounded bg-primary px-2 py-1 text-primary-foreground hover:opacity-90 disabled:opacity-50">
              Create read-only link
            </button>
          )}
          {error && <p className="mt-2 text-red-700 dark:text-red-300" role="alert">{error}</p>}
        </div>
      )}
    </div>
  );
}
