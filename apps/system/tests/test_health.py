"""Tests for apps.system.health — op-inject health (ace-web#636)."""
import pytest

from apps.system import health

# ---------------------------------------------------------------------------
# env_inject_health
# ---------------------------------------------------------------------------


def test_env_inject_unknown_when_status_file_missing(settings, tmp_path):
    settings.ACE_OP_INJECT_STATUS_PATH = str(tmp_path / "absent")
    assert health.env_inject_health() == {"status": "unknown", "error": None}


def test_env_inject_ok(settings, tmp_path):
    p = tmp_path / "op-inject.status"
    p.write_text("ok\n")
    settings.ACE_OP_INJECT_STATUS_PATH = str(p)
    assert health.env_inject_health() == {"status": "ok", "error": None}


def test_env_inject_failed_carries_stderr_excerpt(settings, tmp_path):
    p = tmp_path / "op-inject.status"
    p.write_text("failed\n[ERROR] item 'X' does not have a field 'y'\n")
    settings.ACE_OP_INJECT_STATUS_PATH = str(p)
    out = health.env_inject_health()
    assert out["status"] == "failed"
    assert "[ERROR]" in out["error"]


def test_env_inject_skipped_has_no_error(settings, tmp_path):
    p = tmp_path / "op-inject.status"
    p.write_text("skipped\nOP_SERVICE_ACCOUNT_TOKEN not set\n")
    settings.ACE_OP_INJECT_STATUS_PATH = str(p)
    assert health.env_inject_health() == {"status": "skipped", "error": None}


# ---------------------------------------------------------------------------
# get_version_info composition
# ---------------------------------------------------------------------------


@pytest.mark.django_db
def test_get_version_info_includes_health_blocks(monkeypatch):
    from apps.system import api as system_api
    from apps.system.schemas import VersionOut

    monkeypatch.setattr(
        "apps.system.version.check_version",
        lambda p: {
            "plugin_found": True,
            "plugin_version": "1.0",
            "remote_version": "1.0",
            "update_available": False,
            "plugin_path": "/app/vendor/ace",
        },
    )
    monkeypatch.setattr(
        "apps.system.health.env_inject_health",
        lambda: {"status": "failed", "error": "boom"},
    )
    data = system_api.get_version_info()
    assert "nova_auth" not in data
    assert data["env_inject"]["status"] == "failed"
    VersionOut.model_validate(data)
