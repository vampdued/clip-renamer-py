"""tests/test_phase2_3_audit_fixes.py — Regression tests for Phase 2 CLI & Phase 3 GUI/Media fixes."""

from __future__ import annotations

import inspect
import json
import sys
from pathlib import Path
from unittest.mock import MagicMock

import cli.mcp_setup as mcp_setup
from cli.__main__ import main as cli_main
from media_utils import MediaInspector
from settings_store import AppConfig, SettingsStore


def test_cli_unknown_flag_emits_json_and_exits_2(capsys):
    code = cli_main(["--definitely-not-a-real-flag"])
    out = capsys.readouterr()
    assert code == 2
    payload = json.loads(out.err)
    assert payload["error"]["code"] == "usage"


def test_cli_working_set_update_bad_json_exits_2(tmp_path, capsys):
    code = cli_main(["--data-dir", str(tmp_path), "working-set-update", "--json", "{bad-json", "--yes"])
    out = capsys.readouterr()
    assert code == 2
    payload = json.loads(out.err)
    assert payload["error"]["code"] == "usage"
    assert payload["data_dir"] == str(tmp_path)


def test_mcp_setup_frozen_repo_root_avoids_internal(tmp_path, monkeypatch):
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.chdir(tmp_path)
    assert mcp_setup.get_repo_root() == tmp_path


def test_mcp_setup_verify_default_timeout_supports_cold_frozen_start():
    sig = inspect.signature(mcp_setup.verify_stdio_connection)
    assert sig.parameters["timeout_s"].default >= 30.0


def test_media_utils_generate_thumbnail_captures_output(tmp_path, monkeypatch):
    import media_utils

    video = tmp_path / "clip.mp4"
    video.write_bytes(b"fake")
    captured_kwargs = {}

    def fake_run(cmd, **kwargs):
        captured_kwargs.update(kwargs)
        Path(cmd[-1]).write_bytes(b"jpg")
        return MagicMock(returncode=0)

    monkeypatch.setattr(media_utils.subprocess, "run", fake_run)
    thumb = MediaInspector().generate_thumbnail(str(video), str(tmp_path / "thumbs"))
    assert thumb is not None
    assert captured_kwargs.get("capture_output") is True


def test_settings_store_persists_custom_ffmpeg_paths(tmp_path):
    store = SettingsStore(str(tmp_path / "settings.json"))
    cfg = AppConfig(ffmpeg_path="C:/ffmpeg/bin/ffmpeg.exe", ffprobe_path="C:/ffmpeg/bin/ffprobe.exe")
    assert store.save(cfg) is True
    loaded = SettingsStore(str(tmp_path / "settings.json")).load()
    assert loaded.ffmpeg_path == "C:/ffmpeg/bin/ffmpeg.exe"
    assert loaded.ffprobe_path == "C:/ffmpeg/bin/ffprobe.exe"


def test_no_vfap_user_facing_strings_in_gui_dialogs():
    repo_root = Path(__file__).resolve().parent.parent
    for rel in ("ui/dialogs/clip_database_dialog.py", "ui/dialogs/database_dialog.py"):
        text = (repo_root / rel).read_text(encoding="utf-8")
        assert '"Publish to V.FaP..."' not in text
        assert '"Publish Selected to V.FaP..."' not in text
        assert "V.FaP Status:" not in text
        assert "V.FaP schema" not in text
