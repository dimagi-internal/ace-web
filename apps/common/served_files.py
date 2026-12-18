"""Headers for a response whose bytes and type come from someone else's file.

Drive files and simulation captures are served on the shared labs origin
with a Content-Type taken from Drive (or from what the capture was stored
as). A file a browser would run as a document there — HTML, XHTML, SVG,
XML — would run with this origin's cookies. Every such response goes
through :func:`harden`:

- ``X-Content-Type-Options: nosniff`` so the declared type is the type;
- ``Content-Security-Policy: sandbox`` so a file opened directly renders in
  an opaque origin with scripts off (images still draw, text still reads);
- the active document types go out as ``attachment``: a direct visit
  downloads instead of rendering. The SPA reads these through ``fetch`` and
  is unaffected by either header.

PDFs are left out of the sandbox: Chrome refuses to draw a PDF in a
sandboxed document, and the PDF viewer is its own isolated origin.
"""
from __future__ import annotations

from urllib.parse import quote

from django.http import HttpResponse

#: Types a browser renders as an active document (script-capable).
ACTIVE_TYPES = frozenset({
    "text/html",
    "application/xhtml+xml",
    "image/svg+xml",
    "text/xml",
    "application/xml",
    "text/xsl",
    "application/xslt+xml",
})

_UNSANDBOXED = frozenset({"application/pdf"})


def base_type(content_type: str) -> str:
    return (content_type or "").split(";", 1)[0].strip().lower()


def harden(response: HttpResponse, *, filename: str = "") -> HttpResponse:
    """Apply the served-file headers to ``response`` in place and return it."""
    ctype = base_type(response.get("Content-Type", ""))
    response["X-Content-Type-Options"] = "nosniff"
    if ctype not in _UNSANDBOXED:
        response["Content-Security-Policy"] = "sandbox"
    if ctype in ACTIVE_TYPES:
        disposition = "attachment"
        if filename:
            disposition += f"; filename*=UTF-8''{quote(filename)}"
        response["Content-Disposition"] = disposition
    return response
