import { ExternalLink } from "lucide-react";

import type { LinkStatus, SimulationLink } from "@/api/simulations";
import { cn } from "@/lib/utils";

import { realTime } from "./SimulationDetail";

/** Only a link to something that really exists outside the simulation says so; nothing
 *  else is tagged (Jon, 2026-12-09). */
const PROVENANCE_WORDS: Record<string, string> = { real: "real" };

const STATUS: Record<string, { label: string; cls: string }> = {
  ok: {
    label: "opens",
    cls: "border-emerald-600/40 text-emerald-700 dark:text-emerald-300",
  },
  needs_access: {
    label: "needs access",
    cls: "border-amber-600/50 text-amber-800 dark:text-amber-300",
  },
  login_required: {
    label: "sign-in required",
    cls: "border-sky-600/40 text-sky-800 dark:text-sky-300",
  },
};

export function LinkStatusChip({ status }: { status: LinkStatus | null }) {
  const known = status ? STATUS[status] : undefined;
  return (
    <span
      data-link-status={status ?? "not-recorded"}
      className={cn(
        "inline-flex shrink-0 items-center rounded border px-1.5 py-0.5 text-[10px]",
        known ? known.cls : "border-border text-muted-foreground",
      )}
    >
      {known ? known.label : status ? status.replace(/_/g, " ") : "status not recorded"}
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
