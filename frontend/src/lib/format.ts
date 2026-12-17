export function formatUsd(value: number, partial = false): string {
  const fixed = value < 0.01 && value > 0 ? value.toFixed(4) : value.toFixed(2);
  return partial ? `~$${fixed}*` : `$${fixed}`;
}

export function formatDuration(seconds: number): string {
  if (seconds <= 0) return "<1s";
  if (seconds < 60) return `${seconds}s`;
  const m = Math.floor(seconds / 60);
  const s = seconds % 60;
  if (m < 60) return s ? `${m}m ${s}s` : `${m}m`;
  const h = Math.floor(m / 60);
  const mm = m % 60;
  return mm ? `${h}h ${mm}m` : `${h}h`;
}

export function formatTokens(n: number): string {
  if (n >= 1_000_000) return `${(n / 1_000_000).toFixed(1)}M`;
  if (n >= 1_000) return `${(n / 1_000).toFixed(1)}k`;
  return String(n);
}

export function formatCacheHitRatio(ratio: number): string {
  return `${Math.round(ratio * 100)}%`;
}

export interface CostTokenBreakdown {
  input_tokens: number;
  output_tokens: number;
  cache_creation_tokens: number;
  cache_read_tokens: number;
}

/** Sum across input + output + cache_creation + cache_read. */
export function totalTokens(t: CostTokenBreakdown): number {
  return (
    t.input_tokens + t.output_tokens + t.cache_creation_tokens + t.cache_read_tokens
  );
}

// The plugin uses YYYYMMDD-HHMM as the run id (e.g. "20260503-0835").
// Render it as a friendly local datetime when we recognise the format,
// fall back to the raw id otherwise.
const RUN_ID_DATE_RE = /^(\d{4})(\d{2})(\d{2})-(\d{2})(\d{2})$/;

export function formatRunId(runId: string): string {
  const m = RUN_ID_DATE_RE.exec(runId);
  if (!m) return runId;
  const [, y, mo, d, hh, mm] = m;
  const date = new Date(Number(y), Number(mo) - 1, Number(d), Number(hh), Number(mm));
  if (Number.isNaN(date.getTime())) return runId;
  return date.toLocaleString(undefined, {
    month: "short",
    day: "numeric",
    hour: "numeric",
    minute: "2-digit",
  });
}
