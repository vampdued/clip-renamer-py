"""Headless unit tests for update checking, SHA-256 verification, portable staging, and CLI binding."""

from __future__ import annotations

import hashlib
import io
import json
import threading
import zipfile
from collections.abc import Callable
from contextlib import redirect_stdout
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest

from clip_renamer.adapters.cli import build_parser, run_cli
from clip_renamer.core.errors import ExternalServiceError
from clip_renamer.core.facade import ClipRenamerCore
from clip_renamer.core.updater import (
    UpdaterService,
    build_portable_updater_script,
    cleanup_updates_dir,
    detect_install_mode,
    extract_portable_zip,
    is_newer_version,
    parse_semver,
    parse_sha256sums,
    should_auto_check,
    verify_file_sha256,
)
from clip_renamer.storage.data_dir import PORTABLE_MARKER, DataDirectory
from clip_renamer.storage.settings import AppConfig


class _FakeUpdateTransport:
    def __init__(
        self,
        release_payload: dict[str, Any],
        texts: dict[str, str] | None = None,
        blobs: dict[str, bytes] | None = None,
    ) -> None:
        self._payload = release_payload
        self._texts = texts or {}
        self._blobs = blobs or {}

    def fetch_latest_release(self) -> dict[str, Any]:
        return self._payload

    def fetch_text(self, url: str) -> str:
        if url not in self._texts:
            raise ExternalServiceError(f"Missing text URL: {url}")
        return self._texts[url]

    def download_file(
        self,
        url: str,
        dest_path: Path,
        *,
        on_progress: Callable[[int, int], None] | None = None,
        cancel_event: threading.Event | None = None,
    ) -> Path:
        if cancel_event is not None and cancel_event.is_set():
            raise ExternalServiceError("cancelled")
        data = self._blobs[url]
        dest_path.parent.mkdir(parents=True, exist_ok=True)
        dest_path.write_bytes(data)
        if on_progress is not None:
            on_progress(len(data), len(data))
        return dest_path


def _make_portable_zip_bytes(exe_bytes: bytes = b"MZ-new") -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("ClipRenamer/ClipRenamer.exe", exe_bytes)
        zf.writestr("ClipRenamer/portable.txt", "portable")
        zf.writestr("ClipRenamer/_internal/lib.dll", b"dll")
    return buf.getvalue()


def test_semver_comparison_and_install_mode_detection(tmp_path: Path) -> None:
    assert parse_semver("v2.0.2") == (2, 0, 2)
    assert is_newer_version("v2.0.2", "2.0.1") is True
    assert is_newer_version("2.1.0", "2.0.9") is True
    assert is_newer_version("2.0.1", "2.0.1") is False
    assert is_newer_version("2.0.0", "2.0.1") is False
    assert is_newer_version("2.1.0-beta.1", "2.0.1") is False

    app_dir = tmp_path / "ClipRenamer"
    app_dir.mkdir()
    exe = app_dir / "ClipRenamer.exe"
    exe.write_bytes(b"exe")

    assert detect_install_mode(is_frozen=False, executable_path=exe) == "source"
    assert detect_install_mode(is_frozen=True, executable_path=exe) == "installer"
    (app_dir / PORTABLE_MARKER).write_text("portable", encoding="utf-8")
    assert detect_install_mode(is_frozen=True, executable_path=exe) == "portable"


def test_auto_check_cadence_and_skip_policy() -> None:
    now = datetime(2026, 12, 1, 12, 0, 0, tzinfo=timezone.utc)
    cfg = AppConfig()
    assert should_auto_check(cfg, now=now) is True

    cfg.auto_update_check = False
    assert should_auto_check(cfg, now=now) is False

    cfg.auto_update_check = True
    cfg.last_update_check_at = (now - timedelta(hours=12)).strftime("%Y-%m-%dT%H:%M:%SZ")
    assert should_auto_check(cfg, now=now) is False

    cfg.last_update_check_at = (now - timedelta(hours=25)).strftime("%Y-%m-%dT%H:%M:%SZ")
    assert should_auto_check(cfg, now=now) is True


def test_check_for_updates_skip_and_prerelease_filtering() -> None:
    payload = {
        "tag_name": "v2.0.2",
        "html_url": "https://github.com/vampdued/clip-renamer-py/releases/tag/v2.0.2",
        "body": "## Highlights\n- Faster scanning",
        "published_at": "2026-12-01T10:00:00Z",
        "draft": False,
        "prerelease": False,
        "assets": [
            {
                "name": "ClipRenamer-2.0.2-setup.exe",
                "browser_download_url": "https://example.com/ClipRenamer-2.0.2-setup.exe",
                "size": 1024,
            },
            {
                "name": "SHA256SUMS.txt",
                "browser_download_url": "https://example.com/SHA256SUMS.txt",
                "size": 128,
            },
        ],
    }
    svc = UpdaterService(_FakeUpdateTransport(payload), current_version="2.0.1", install_mode="installer")
    cfg = AppConfig(skipped_update_version="2.0.2")

    skipped_res = svc.check_for_updates(cfg, respect_skip=True)
    assert skipped_res.status == "skipped"
    assert not skipped_res.update_available
    assert cfg.last_update_check_at.endswith("Z")

    manual_res = svc.check_for_updates(cfg, respect_skip=False)
    assert manual_res.status == "update_available"
    assert manual_res.update_available
    assert manual_res.asset is not None
    assert manual_res.asset.name == "ClipRenamer-2.0.2-setup.exe"

    # Pre-releases must never trigger an update
    pre_payload = dict(payload, prerelease=True, tag_name="v2.1.0")
    pre_svc = UpdaterService(_FakeUpdateTransport(pre_payload), current_version="2.0.1", install_mode="installer")
    assert pre_svc.check_for_updates(cfg, respect_skip=False).status == "up_to_date"


def test_download_sha256_verification_and_portable_staging(tmp_path: Path) -> None:
    zip_bytes = _make_portable_zip_bytes()
    digest = hashlib.sha256(zip_bytes).hexdigest()
    sums_url = "https://example.com/SHA256SUMS.txt"
    zip_url = "https://example.com/ClipRenamer-2.0.2-portable.zip"
    payload = {
        "tag_name": "v2.0.2",
        "html_url": "https://github.com/vampdued/clip-renamer-py/releases/tag/v2.0.2",
        "body": "Notes",
        "published_at": "2026-12-01T10:00:00Z",
        "draft": False,
        "prerelease": False,
        "assets": [
            {"name": "ClipRenamer-2.0.2-portable.zip", "browser_download_url": zip_url, "size": len(zip_bytes)},
            {"name": "SHA256SUMS.txt", "browser_download_url": sums_url, "size": 100},
        ],
    }

    good_transport = _FakeUpdateTransport(
        payload,
        texts={sums_url: f"{digest}  ClipRenamer-2.0.2-portable.zip\n"},
        blobs={zip_url: zip_bytes},
    )
    svc = UpdaterService(good_transport, current_version="2.0.1", install_mode="portable")
    res = svc.check_for_updates(AppConfig(), respect_skip=False)
    prepared = svc.download_and_verify(res, tmp_path / "updates")
    assert prepared.install_mode == "portable"
    assert prepared.download_path.is_file()
    assert prepared.staged_dir is not None
    assert (prepared.staged_dir / "ClipRenamer.exe").is_file()
    assert verify_file_sha256(prepared.download_path, digest)

    script = build_portable_updater_script(
        parent_pid=4321,
        target_dir=tmp_path / "app",
        staged_root=prepared.staged_dir,
    )
    assert "portable.txt" in script
    assert "clip-renamer-mcp.exe" in script
    assert ".update-backup-" in script

    assert cleanup_updates_dir(tmp_path / "updates") >= 2
    assert not list((tmp_path / "updates").iterdir())

    # Checksum mismatch must fail and delete the corrupt artifact
    bad_transport = _FakeUpdateTransport(
        payload,
        texts={sums_url: f"{'0' * 64}  ClipRenamer-2.0.2-portable.zip\n"},
        blobs={zip_url: zip_bytes},
    )
    bad_svc = UpdaterService(bad_transport, current_version="2.0.1", install_mode="portable")
    with pytest.raises(ExternalServiceError, match="SHA-256 verification failed"):
        bad_svc.download_and_verify(res, tmp_path / "bad_updates")
    assert not (tmp_path / "bad_updates" / "ClipRenamer-2.0.2-portable.zip").exists()


def test_zip_slip_and_sha256sums_parser(tmp_path: Path) -> None:
    sums = parse_sha256sums(f"# comment\n{'a' * 64} *dist/ClipRenamer-2.0.2-setup.exe\nbadline\n")
    assert sums == {"ClipRenamer-2.0.2-setup.exe": "a" * 64}

    evil_zip = tmp_path / "evil.zip"
    with zipfile.ZipFile(evil_zip, "w") as zf:
        zf.writestr("../../outside.txt", "boom")
    with pytest.raises(ExternalServiceError, match="Unsafe zip member path"):
        extract_portable_zip(evil_zip, tmp_path / "stage")


def test_facade_and_cli_update_check_command(tmp_path: Path) -> None:
    parser = build_parser()
    ns = parser.parse_args(["update-check"])
    assert ns._spec.name == "update.check"

    data_dir = DataDirectory(tmp_path / "data").ensure_exists()
    core = ClipRenamerCore(
        data_dir=data_dir,
        update_transport=_FakeUpdateTransport(
            {
                "tag_name": "v2.9.9",
                "html_url": "https://github.com/vampdued/clip-renamer-py/releases/tag/v2.9.9",
                "body": "CLI test note",
                "published_at": "2026-12-01T00:00:00Z",
                "draft": False,
                "prerelease": False,
                "assets": [],
            }
        ),
    )
    try:
        out = core.invoke_command("update.check")
        assert out["update_available"] is True
        assert out["latest_version"] == "2.9.9"
    finally:
        core.close()

    # Also verify CLI offline execution exits 0 cleanly with JSON envelope when mocked? Wait: real CLI binds HttpUpdateTransport,
    # so we test argument parsing + facade binding cleanly above without hitting GitHub live.
    buf = io.StringIO()
    with redirect_stdout(buf):
        rc = run_cli(["--data-dir", str(data_dir.root), "workspace-list"])
    assert rc == 0
    assert json.loads(buf.getvalue())["ok"] is True
