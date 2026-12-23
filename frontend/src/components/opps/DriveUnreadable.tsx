import { cn } from "@/lib/utils";

/**
 * Words for "Google Drive did not answer", kept in one place so every page
 * says the same thing: we could not read it, that is not the same as it being
 * gone, and here is what to do (server side: apps/opps/drive_health.py).
 */
export const DRIVE_UNREADABLE = "drive_unreadable";
export const DRIVE_UNREADABLE_TITLE = "We couldn't read this from Google Drive";
export const DRIVE_UNREADABLE_TEXT =
  "We couldn't read this from Google Drive just now. This does not mean anything is missing " +
  "or deleted. Try again in a few minutes. If it still doesn't load, tell the person who " +
  "shared it with you.";

/** Payload section names (`unreadable` on the public summary) in plain words. */
const SECTION_WORDS: Record<string, string> = {
  opp: "the program's name and details",
  decisions: "the decisions",
  decision_edits: "answers people have already given",
  deep_qa: "the in-depth quality checks",
  claims: "what changed because you asked",
  feedback: "the feedback records",
  reactions: "comments on decisions",
};

function joined(words: string[]): string {
  return new Intl.ListFormat("en", { type: "conjunction" }).format(words);
}

/** A page that loaded with holes in it. `sections` names them when known. */
export function DriveIncompleteNotice({
  sections,
  onRetry,
  className,
}: {
  sections?: readonly string[];
  onRetry: () => void;
  className?: string;
}) {
  const names = (sections ?? []).map((s) => SECTION_WORDS[s] ?? s.replace(/_/g, " "));
  return (
    <div
      role="alert"
      className={cn(
        "border border-amber-500/40 bg-amber-500/10 px-4 py-3 text-sm text-foreground",
        className,
      )}
    >
      <p>
        {names.length > 0
          ? `We couldn't read ${joined(names)} from Google Drive just now, so this page leaves that out.`
          : "We couldn't read all of this run from Google Drive just now, so parts of it may look empty."}{" "}
        This does not mean anything is missing or deleted. Try again in a few minutes.
      </p>
      <button
        type="button"
        onClick={onRetry}
        className="mt-2 font-medium underline underline-offset-2 hover:no-underline"
      >
        Try again
      </button>
    </div>
  );
}
