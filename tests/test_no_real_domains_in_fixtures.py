"""This repository is public: test fixtures use placeholder addresses only.

Every email address in a test file must be on a reserved example domain, on
Dimagi's own domains, or on one of the short placeholder domains already in
use. A real outside organisation's domain (a customer or partner) fails here;
use ``example.org`` instead. See CLAUDE.md § Public repo.
"""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

#: Reserved for examples (RFC 2606 / 6761) or owned by Dimagi.
_ALLOWED_SUFFIXES = (
    "example.com", "example.org", "example.net", ".example", ".invalid", ".test",
    "dimagi.com", "dimagi-ai.com", "iam.gserviceaccount.com",
)
#: Short placeholders already in the suite, standing for "some other domain".
_PLACEHOLDERS = {
    "a.org", "b.org", "b.com", "d.com", "x.org", "x.com", "y.com",
    "partner.org", "else.org", "elsewhere.org", "evil.com", "acme.health", "b.c",
}

_EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@([A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+)")


def _test_files():
    globs = [
        "apps/*/tests/**/*.py", "tests/**/*.py", "e2e/**/*.ts",
        "frontend/src/**/__tests__/**/*.ts", "frontend/src/**/__tests__/**/*.tsx",
        "frontend/src/**/*.test.ts", "frontend/src/**/*.test.tsx",
    ]
    seen = set()
    for g in globs:
        for p in ROOT.glob(g):
            if "node_modules" in p.parts or p in seen:
                continue
            seen.add(p)
            yield p


def _allowed(domain: str) -> bool:
    d = domain.lower().rstrip(".")
    if d in _PLACEHOLDERS:
        return True
    if any(d == s.lstrip(".") or d.endswith("." + s.lstrip(".")) for s in _ALLOWED_SUFFIXES):
        return True
    # "partner.org.evil.com"-style lookalikes are built from placeholders.
    return any(d.endswith("." + p) for p in _PLACEHOLDERS)


def test_test_fixtures_use_placeholder_email_domains():
    offenders = []
    for path in _test_files():
        text = path.read_text(encoding="utf-8", errors="ignore")
        for m in _EMAIL.finditer(text):
            domain = m.group(1)
            # A file extension or package path is not an email domain.
            if domain.lower().endswith((".py", ".ts", ".tsx", ".js", ".json", ".svg")):
                continue
            if re.fullmatch(r"[0-9.]+", domain):  # user@127.0.0.1 in a URL
                continue
            if not _allowed(domain):
                offenders.append(f"{path.relative_to(ROOT)}: {domain}")
    assert not offenders, "real-looking email domains in test files:\n" + "\n".join(
        sorted(set(offenders)))
