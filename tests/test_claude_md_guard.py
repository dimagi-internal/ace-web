"""Guards on CLAUDE.md: it is a current-state index, loaded into every agent session.

Detail belongs in docs/architecture/<topic>.md; history (what changed, when, which
PR) belongs in the PR description and git, not in CLAUDE.md.
"""

import re
from pathlib import Path

CLAUDE_MD = Path(__file__).resolve().parent.parent / "CLAUDE.md"
CEILING_CHARS = 60_000

ISO_DATE = re.compile(r"\b20\d\d-\d\d-\d\d\b")
PR_REF = re.compile(r"\(#\d+\)|\bPRs? #\d+|\b[\w-]+#\d+\b")


def test_claude_md_size():
    size = len(CLAUDE_MD.read_text(encoding="utf-8"))
    assert size <= CEILING_CHARS, (
        f"CLAUDE.md is {size:,} chars (ceiling {CEILING_CHARS:,}). Move detail to "
        "docs/architecture/<topic>.md and leave a one-line pointer; history belongs "
        "in the PR description."
    )


def test_claude_md_has_no_history():
    offenders = [
        f"{n}: {line.strip()}"
        for n, line in enumerate(CLAUDE_MD.read_text(encoding="utf-8").splitlines(), 1)
        if ISO_DATE.search(line) or PR_REF.search(line)
    ]
    assert not offenders, (
        "CLAUDE.md is current state only — state the rule as it holds now; put when "
        "and why it changed in the PR description:\n" + "\n".join(offenders)
    )
