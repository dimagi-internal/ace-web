"""Tests for resolve_ace_root_folder_id in apps/opps/access.py.

After multi-tenancy (Phase A, 2026-04-27), the resolver reads from a
Workspace's `drive_root_folder_id` instead of `settings.ACE_DRIVE_ROOT_FOLDER_ID`.
The settings value is now a migration-only seed, not a runtime value.
"""
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

from apps.opps.access import resolve_ace_root_folder_id as _resolve_ace_root_folder_id


def test_returns_workspace_drive_root_folder_id():
    ws = SimpleNamespace(drive_root_folder_id="folder-from-workspace")
    assert _resolve_ace_root_folder_id(ws) == "folder-from-workspace"


def test_returns_none_when_workspace_is_none():
    assert _resolve_ace_root_folder_id(None) is None


def test_returns_none_when_drive_root_folder_id_is_empty():
    ws = SimpleNamespace(drive_root_folder_id="")
    assert _resolve_ace_root_folder_id(ws) is None


def test_default_setting_is_empty_string():
    """ACE_DRIVE_ROOT_FOLDER_ID is migration-only (read by
    apps/workspaces/migrations/0002_seed_dimagi_team.py to seed the founding
    workspace) and not used at runtime. The default is empty so the public
    repo doesn't embed any specific tenant's folder id; deployments that
    need the seed inject it via the env (e.g. AWS Secrets Manager). The
    seed migration handles an empty value by skipping the seed."""
    from django.conf import settings

    assert settings.ACE_DRIVE_ROOT_FOLDER_ID == ""


def test_test_settings_ignore_the_shell_environment():
    """ACE's machines export ACE_DRIVE_ROOT_FOLDER_ID, so config.settings.test
    must drop it: otherwise results depend on where the suite runs."""
    env = {**os.environ, "ACE_DRIVE_ROOT_FOLDER_ID": "folder-from-shell"}
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            "from config.settings import test; print(repr(test.ACE_DRIVE_ROOT_FOLDER_ID))",
        ],
        cwd=Path(__file__).resolve().parents[3],
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    assert result.stdout.strip() == "''"
