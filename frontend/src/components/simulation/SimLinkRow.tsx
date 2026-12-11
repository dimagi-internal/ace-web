import { ExternalLink } from "lucide-react";

import type { LinkStatus, SimulationLink } from "@/api/simulations";
import { cn } from "@/lib/utils";

import { realTime } from "./SimulationDetail";

/** Only a link to something that really exists outside the simulation says so; nothing
 *  else is tagged (Jon, 2026-12-09). */
const PROVENANCE_WORDS: Record<string, string> = { real: "real" };

const GOOD = "border-emerald-600/40 text-emerald-700 dark:text-emerald-300";
const WARN = "border-amber-600/50 text-amber-800 dark:text-amber-300";
const INFO = "border-sky-600/40 text-sky-800 dark:text-sky-300";
const BAD = "border-red-600/40 text-red-700 dark:text-red-300";
const NEUTRAL = "border-border text-muted-foreground";

/** Every status ACE's link checker writes. */
const STATUS: Record<string, { label: string; cls: string }> = {
  ok: { label: "opens", cls: GOOD },
  needs_access: { label: "needs access", cls: WARN },
  login_required: { label: "sign-in required", cls: INFO },
  not_found: { label: "Not found", cls: BAD },
  forbidden: { label: "No access", cls: WARN },
  wrong_page: { label: "Wrong page", cls: WARN },
  error: { label: "Error", cls: BAD },
};

/** The chip for a link status: a known status in words, `http_<n>` as "HTTP <n>", anything
 *  else neutral and as written. */
export function linkStatusChip(status: string | null | undefined): { label: string; cls: string } {
  if (!status) return { label: "status not recorded", cls: NEUTRAL };
  const known = STATUS[status];
  if (known) return known;
  const http = status.match(/^http_(\d{3})$/i);
  if (http) return { label: `HTTP ${http[1]}`, cls: Number(http[1]) >= 500 ? BAD : WARN };
  return { label: status, cls: NEUTRAL };
}

export function LinkStatusChip({ status, checkedAt }: { status: LinkStatus | null | undefined; checkedAt?: string | null }) {
  const chip = linkStatusChip(status);
  return (
    <span
      data-link-status={status ?? "not-recorded"}
      title={checkedAt ? `Checked ${realTime(checkedAt)}` : undefined}
      className={cn("inline-flex shrink-0 items-center rounded border px-1.5 py-0.5 text-[10px] font-normal", chip.cls)}
    >
      {chip.label}
    </span>
  );
}

/**
 * A live link (or a registry entry): where it goes, whether it shows real,
 * synthetic or simulated things, who can open it, and how it last opened.
 * A missing field reads "not recorded", never a guess.
 */
export function SimLinkRow({ link }: { link: SimulationLink }) {
  return (
    <li data-testid="sim-link" className="min-w-0 rounded-md border bg-card px-3 py-2 text-xs">
      <div className="flex min-w-0 flex-wrap items-center gap-x-2 gap-y-1">
        <a
          href={link.url}
          target="_blank"
          rel="noreferrer"
          className="inline-flex min-w-0 max-w-full items-center gap-1 break-all font-medium text-primary hover:underline"
        >
          <ExternalLink className="size-3 shrink-0" />
          <span className="min-w-0 break-words">{link.label}</span>
        </a>
        <span className="ml-auto flex shrink-0 items-center gap-1.5">
          {PROVENANCE_WORDS[link.provenance] && (
            <span data-provenance={link.provenance} className="text-[10px] text-muted-foreground">
              {PROVENANCE_WORDS[link.provenance]}
            </span>
          )}
          <LinkStatusChip status={link.status} />
        </span>
      </div>
      <p className="mt-1 break-words text-muted-foreground">
        Access: {link.access ?? <span className="italic">not recorded</span>}
      </p>
      {link.note && <p className="mt-0.5 break-words text-muted-foreground">{link.note}</p>}
      {link.checked_at && (
        <p className="mt-0.5 text-[10px] text-muted-foreground/80">Checked {realTime(link.checked_at)}</p>
      )}
    </li>
  );
}
