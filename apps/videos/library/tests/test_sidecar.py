import json

import pytest

from apps.videos.library.sidecar import (
    AudioSidecar,
    SidecarParseError,
    VideoSidecar,
    parse_audio_sidecar,
    parse_video_sidecar,
)


def test_video_sidecar_roundtrip():
    raw = json.dumps({
        "name": "Drone — village wide",
        "description": "Slow push-in at sunrise.",
        "tags": ["drone", "wide"],
    })
    sc = parse_video_sidecar(raw)
    assert sc == VideoSidecar(
        name="Drone — village wide",
        description="Slow push-in at sunrise.",
        tags=["drone", "wide"],
    )


def test_video_sidecar_description_optional():
    raw = json.dumps({"name": "x", "tags": []})
    sc = parse_video_sidecar(raw)
    assert sc.description is None
    assert sc.tags == []


def test_video_sidecar_missing_name_rejects():
    with pytest.raises(SidecarParseError):
        parse_video_sidecar(json.dumps({"tags": []}))


def test_video_sidecar_malformed_json_rejects():
    with pytest.raises(SidecarParseError):
        parse_video_sidecar("{not json}")


def test_audio_sidecar_roundtrip():
    raw = json.dumps({
        "voice_id": "abc",
        "model": "eleven_turbo_v2",
        "text": "Hello world.",
        "duration_sec": 1.5,
        "generated_at": "2026-05-15T18:23:11Z",
    })
    sc = parse_audio_sidecar(raw)
    assert sc == AudioSidecar(
        voice_id="abc",
        model="eleven_turbo_v2",
        text="Hello world.",
        duration_sec=1.5,
        generated_at="2026-05-15T18:23:11Z",
    )


def test_audio_sidecar_duration_optional():
    raw = json.dumps({
        "voice_id": "abc",
        "model": "m",
        "text": "t",
        "duration_sec": None,
        "generated_at": "2026-05-15T18:23:11Z",
    })
    sc = parse_audio_sidecar(raw)
    assert sc.duration_sec is None


# Exactly what connect-videos' ``synthesize()`` (src/lib/voiceover.ts)
# writes: the legacy fields plus ElevenLabs' /with-timestamps
# ``alignment`` object, serialized with JSON.stringify(..., null, 2).
RENDERER_AUDIO_SIDECAR = {
    "voice_id": "21m00Tcm4TlvDq8ikWAM",
    "model": "eleven_multilingual_v2",
    "text": "Hi.",
    "duration_sec": 0.42,
    "generated_at": "2026-12-16T10:00:00.000Z",
    "alignment": {
        "characters": ["H", "i", "."],
        "character_start_times_seconds": [0.0, 0.09, 0.19],
        "character_end_times_seconds": [0.09, 0.19, 0.42],
    },
}


def test_audio_sidecar_accepts_renderer_alignment():
    sc = parse_audio_sidecar(json.dumps(RENDERER_AUDIO_SIDECAR, indent=2))
    assert sc.alignment is not None
    assert sc.alignment.characters == ["H", "i", "."]
    assert sc.alignment.character_start_times_seconds == [0.0, 0.09, 0.19]
    assert sc.alignment.character_end_times_seconds == [0.09, 0.19, 0.42]


def test_audio_sidecar_accepts_null_alignment():
    """The renderer writes ``alignment: null`` when ElevenLabs omits it."""
    sc = parse_audio_sidecar(json.dumps({**RENDERER_AUDIO_SIDECAR, "alignment": None}))
    assert sc.alignment is None


def test_audio_sidecar_alignment_still_strict():
    bad = {**RENDERER_AUDIO_SIDECAR, "alignment": {"characters": ["H"]}}
    with pytest.raises(SidecarParseError):
        parse_audio_sidecar(json.dumps(bad))
    with pytest.raises(SidecarParseError):
        parse_audio_sidecar(json.dumps({**RENDERER_AUDIO_SIDECAR, "surprise": 1}))
