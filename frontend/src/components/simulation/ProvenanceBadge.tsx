import type { Provenance } from "@/api/simulations";
import { cn } from "@/lib/utils";

const STYLE: Record<Provenance, string> = {
  real: "border-emerald-600/40 bg-emerald-50 text-emerald-800 dark:bg-emerald-950 dark:text-emerald-200",
  synthetic: "border-sky-600/40 bg-sky-50 text-sky-800 dark:bg-sky-950 dark:text-sky-200",
  simulated: "border-amber-600/40 bg-amber-50 text-amber-900 dark:bg-amber-950 dark:text-amber-200",
  unlabelled: "border-red-600/60 bg-red-50 text-red-800 dark:bg-red-950 dark:text-red-200",
};

export const PROVENANCE_HELP: Record<Provenance, string> = {
  real: "Captured from a live system at that state",
  synthetic: "Real systems, generated data",
  simulated: "Produced by a simulator",
  unlabelled: "The producer gave no provenance label",
};

export function ProvenanceBadge({ value, className }: { value: Provenance; className?: string }) {
  return (
    <span
      title={PROVENANCE_HELP[value]}
      data-provenance={value}
      className={cn(
        "inline-flex shrink-0 items-center rounded-full border px-2 py-0.5 text-[11px] font-medium uppercase tracking-wide",
        STYLE[value],
        className,
      )}
    >
      {value === "unlabelled" ? "no label" : value}
    </span>
  );
}
