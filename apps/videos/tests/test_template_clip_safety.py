"""No video template or generation prompt may offer a clip that shows real people's data.

``web-microplan`` is a screen recording of a live programme: worker names and
another organisation's results are readable in it. The clip stays in the shared
media library, so the templates are what keep it out of new videos.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from apps.videos.templates import _FILE_MAP

TEMPLATES_DIR = (
    Path(__file__).resolve().parents[3] / "video-production/connect-videos/templates"
)

# Library filename stem, then the Drive ids of its shortcut and of the recording.
UNSAFE_CLIP_MARKERS = (
    "web-microplan",
    "17sTuAOPgJUvWLrbGlSYhOE2LAxL5pSXP",
    "1UC6QSQB2rMcDYBKcZ3Wmj-cqx7dY6Kno",
)

TEMPLATE_FILES = sorted(p for p in TEMPLATES_DIR.rglob("*") if p.is_file())


def test_every_template_kit_is_scanned():
    kits = {p.parent.name for p in TEMPLATE_FILES}
    assert "partnership-pitch" in kits
    assert len(TEMPLATE_FILES) >= len(kits) * len(_FILE_MAP)


@pytest.mark.parametrize("path", TEMPLATE_FILES, ids=lambda p: f"{p.parent.name}/{p.name}")
def test_template_does_not_reference_an_unsafe_clip(path):
    text = path.read_text(encoding="utf-8")
    found = [marker for marker in UNSAFE_CLIP_MARKERS if marker in text]
    assert not found, f"{path.parent.name}/{path.name} offers a clip showing real names: {found}"
