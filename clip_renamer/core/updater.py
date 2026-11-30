"""Application update checker, SHA-256 verifier, and Windows installer/portable handoff (0 Qt)."""

from __future__ import annotations

import contextlib
import hashlib
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import zipfile
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal, Protocol, cast
from urllib.parse import urlparse

from clip_renamer.core.errors import ExternalServiceError
from clip_renamer.storage.data_dir import PORTABLE_MARKER
from clip_renamer.storage.settings import AppConfig
from clip_renamer.version import APP_VERSION

GITHUB_OWNER = "vampdued"
GITHUB_REPO = "clip-renamer-py"
RELEASES_API_URL = f"https://api.github.com/repos/{GITHUB_OWNER}/{GITHUB_REPO}/releases/latest"
RELEASES_HTML_URL = f"https://github.com/{GITHUB_OWNER}/{GITHUB_REPO}/releases"
UPDATE_CHECK_INTERVAL_S = 24 * 60 * 60
_SEMVER_RE = re.compile(r"^v?(\d+(?:\.\d+)*)$")

InstallMode = Literal["installer", "portable", "source"]
UpdateStatus = Literal["up_to_date", "update_available", "skipped"]


class UpdateTransport(Protocol):
    """Abstract HTTP transport for release metadata and binary downloads."""

    def fetch_latest_release(self) -> dict[str, Any]: ...

    def fetch_text(self, url: str) -> str: ...

    def download_file(
        self,
        url: str,
        dest_path: Path,
        *,
        on_progress: Callable[[int, int], None] | None = None,
        cancel_event: threading.Event | None = None,
    ) -> Path: ...


@dataclass(frozen=True, slots=True)
class UpdateAsset:
    """Single downloadable file attached to a GitHub release."""

    name: str
    download_url: str
    size: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {"name": self.name, "download_url": self.download_url, "size": self.size}


@dataclass(frozen=True, slots=True)
class ReleaseInfo:
    """Parsed metadata for a GitHub release."""

    tag_name: str
    version: str
    html_url: str
    body: str
    published_at: str
    draft: bool
    prerelease: bool
    assets: tuple[UpdateAsset, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "tag_name": self.tag_name,
            "version": self.version,
            "html_url": self.html_url,
            "body": self.body,
            "published_at": self.published_at,
            "draft": self.draft,
            "prerelease": self.prerelease,
            "assets": [a.to_dict() for a in self.assets],
        }


@dataclass(frozen=True, slots=True)
class UpdateCheckResult:
    """Evaluated update comparison result for the running application."""

    current_version: str
    latest_version: str
    status: UpdateStatus
    install_mode: InstallMode
    release: ReleaseInfo
    asset: UpdateAsset | None
    checksum_asset: UpdateAsset | None

    @property
    def update_available(self) -> bool:
        return self.status == "update_available"

    def to_dict(self) -> dict[str, Any]:
        return {
            "current_version": self.current_version,
            "latest_version": self.latest_version,
            "status": self.status,
            "update_available": self.update_available,
            "install_mode": self.install_mode,
            "release_url": self.release.html_url,
            "published_at": self.release.published_at,
            "notes": self.release.body,
            "asset": self.asset.to_dict() if self.asset is not None else None,
            "checksum_asset": self.checksum_asset.to_dict() if self.checksum_asset is not None else None,
        }


@dataclass(frozen=True, slots=True)
class PreparedUpdate:
    """Downloaded and SHA-256 verified update payload ready to apply."""

    version: str
    install_mode: InstallMode
    download_path: Path
    sha256: str
    staged_dir: Path | None = None


def parse_semver(raw: str) -> tuple[int, ...] | None:
    """Parse a strict numeric version string like 'v2.0.1' or '2.0.1'."""
    match = _SEMVER_RE.match(raw.strip())
    if match is None:
        return None
    parts = [int(part) for part in match.group(1).split(".")]
    while len(parts) < 3:
        parts.append(0)
    return tuple(parts)


def normalize_version(raw: str) -> str:
    """Normalize a tag or version string (strip leading 'v')."""
    text = raw.strip()
    if text.lower().startswith("v"):
        return text[1:].strip()
    return text


def is_newer_version(candidate: str, current: str) -> bool:
    """Return True when `candidate` is strictly newer than `current`."""
    cand_tuple = parse_semver(candidate)
    curr_tuple = parse_semver(current)
    if cand_tuple is None or curr_tuple is None:
        return False
    width = max(len(cand_tuple), len(curr_tuple))
    padded_cand = cand_tuple + (0,) * (width - len(cand_tuple))
    padded_curr = curr_tuple + (0,) * (width - len(curr_tuple))
    return padded_cand > padded_curr


def detect_install_mode(*, is_frozen: bool | None = None, executable_path: Path | None = None) -> InstallMode:
    """Detect whether Clip Renamer is running as installed EXE, portable folder, or source."""
    frozen = getattr(sys, "frozen", False) if is_frozen is None else is_frozen
    if not frozen:
        return "source"
    exe = (executable_path or Path(sys.executable)).resolve()
    if (exe.parent / PORTABLE_MARKER).is_file():
        return "portable"
    return "installer"


def parse_release_payload(payload: dict[str, Any]) -> ReleaseInfo:
    """Convert raw GitHub Releases JSON into a typed ReleaseInfo object."""
    tag_name = str(payload.get("tag_name") or "").strip()
    version = normalize_version(tag_name)
    html_url = str(payload.get("html_url") or RELEASES_HTML_URL).strip()
    body = str(payload.get("body") or "").strip()
    published_at = str(payload.get("published_at") or "").strip()
    draft = bool(payload.get("draft", False))
    prerelease = bool(payload.get("prerelease", False))
    assets_raw = payload.get("assets")
    assets: list[UpdateAsset] = []
    if isinstance(assets_raw, list):
        for raw_item in cast(list[object], assets_raw):
            if not isinstance(raw_item, dict):
                continue
            item = cast(dict[str, Any], raw_item)
            name = str(item.get("name") or "").strip()
            url = str(item.get("browser_download_url") or "").strip()
            size = int(item.get("size") or 0)
            if name and url and _is_trusted_release_url(url):
                assets.append(UpdateAsset(name=name, download_url=url, size=size))
    return ReleaseInfo(
        tag_name=tag_name,
        version=version,
        html_url=html_url,
        body=body,
        published_at=published_at,
        draft=draft,
        prerelease=prerelease,
        assets=tuple(assets),
    )


def _is_trusted_release_url(url: str) -> bool:
    parsed = urlparse(url)
    return parsed.scheme == "https" and bool(parsed.netloc)


def parse_sha256sums(text: str) -> dict[str, str]:
    """Parse GNU sha256sum lines (`<hex>  <filename>`) into lowercase digest map."""
    entries: dict[str, str] = {}
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split(None, 1)
        if len(parts) != 2:
            continue
        digest, name = parts[0].lower(), parts[1].lstrip("*").strip()
        if len(digest) == 64 and all(ch in "0123456789abcdef" for ch in digest) and name:
            entries[Path(name).name] = digest
    return entries


def verify_file_sha256(file_path: Path, expected_hex: str) -> bool:
    """Compute SHA-256 of `file_path` and match against `expected_hex`."""
    target = expected_hex.strip().lower()
    if len(target) != 64:
        return False
    digest = hashlib.sha256()
    with file_path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest().lower() == target


def select_assets_for_mode(release: ReleaseInfo, mode: InstallMode) -> tuple[UpdateAsset | None, UpdateAsset | None]:
    """Select the primary binary asset and SHA256SUMS.txt asset for `mode`."""
    checksum_asset = next((a for a in release.assets if a.name == "SHA256SUMS.txt"), None)
    if mode == "source":
        return None, checksum_asset

    preferred_name = (
        f"ClipRenamer-{release.version}-portable.zip"
        if mode == "portable"
        else f"ClipRenamer-{release.version}-setup.exe"
    )
    suffix = "-portable.zip" if mode == "portable" else "-setup.exe"

    primary = next((a for a in release.assets if a.name == preferred_name), None)
    if primary is None:
        primary = next((a for a in release.assets if a.name.endswith(suffix)), None)
    return primary, checksum_asset


def should_auto_check(config: AppConfig, *, now: datetime | None = None) -> bool:
    """Return True if background startup update check is enabled and 24h have elapsed."""
    if not config.auto_update_check:
        return False
    raw = config.last_update_check_at.strip()
    if not raw:
        return True
    try:
        prev = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        if prev.tzinfo is None:
            prev = prev.replace(tzinfo=timezone.utc)
    except ValueError:
        return True
    current = now or datetime.now(timezone.utc)
    if current.tzinfo is None:
        current = current.replace(tzinfo=timezone.utc)
    return (current - prev).total_seconds() >= UPDATE_CHECK_INTERVAL_S


def utc_now_iso(now: datetime | None = None) -> str:
    current = now or datetime.now(timezone.utc)
    if current.tzinfo is None:
        current = current.replace(tzinfo=timezone.utc)
    return current.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def extract_portable_zip(zip_path: Path, stage_dir: Path) -> Path:
    """Safely extract verified portable zip into `stage_dir` and return root folder containing ClipRenamer.exe."""
    if stage_dir.exists():
        shutil.rmtree(stage_dir)
    stage_dir.mkdir(parents=True, exist_ok=True)
    resolved_stage = stage_dir.resolve()

    with zipfile.ZipFile(zip_path, "r") as zf:
        for info in zf.infolist():
            member_path = (resolved_stage / info.filename).resolve()
            if not member_path.is_relative_to(resolved_stage):
                raise ExternalServiceError(f"Unsafe zip member path in update archive: {info.filename}")
        zf.extractall(resolved_stage)

    if (resolved_stage / "ClipRenamer.exe").is_file():
        return resolved_stage
    nested = resolved_stage / "ClipRenamer"
    if (nested / "ClipRenamer.exe").is_file():
        return nested
    for exe in resolved_stage.rglob("ClipRenamer.exe"):
        return exe.parent
    raise ExternalServiceError("Downloaded portable archive is missing ClipRenamer.exe.")


def cleanup_updates_dir(updates_dir: Path) -> int:
    """Remove old downloaded installers, zips, and staging folders cleanly."""
    if not updates_dir.exists():
        return 0
    removed = 0
    for child in list(updates_dir.iterdir()):
        with contextlib.suppress(OSError):
            if child.is_dir():
                shutil.rmtree(child)
            else:
                child.unlink()
            removed += 1
    return removed


def build_portable_updater_script(
    *,
    parent_pid: int,
    target_dir: Path,
    staged_root: Path,
    exe_name: str = "ClipRenamer.exe",
) -> str:
    """Generate a self-contained PowerShell script that atomically updates a portable install."""
    error_log = Path(tempfile.gettempdir()) / "clip-renamer-update-error.log"

    def _ps_quote(value: str) -> str:
        return "'" + value.replace("'", "''") + "'"

    return "\n".join(
        [
            "$ErrorActionPreference = 'Stop'",
            f"$ParentPid = {parent_pid}",
            f"$TargetDir = {_ps_quote(str(target_dir.resolve()))}",
            f"$StagedRoot = {_ps_quote(str(staged_root.resolve()))}",
            f"$ExeName = {_ps_quote(exe_name)}",
            f"$ErrorLog = {_ps_quote(str(error_log))}",
            "$BackupDir = Join-Path $TargetDir (\".update-backup-\" + $ParentPid)",
            "",
            "function Show-UpdateError([string]$Message) {",
            "  try {",
            "    Add-Type -AssemblyName PresentationFramework -ErrorAction SilentlyContinue",
            "    [System.Windows.MessageBox]::Show($Message, 'Clip Renamer Update Failed', 'OK', 'Error') | Out-Null",
            "  } catch {}",
            "}",
            "",
            "# 1. Wait for main GUI process to exit cleanly (up to 30 seconds)",
            "for ($i = 0; $i -lt 120; $i++) {",
            "  if (-not (Get-Process -Id $ParentPid -ErrorAction SilentlyContinue)) { break }",
            "  Start-Sleep -Milliseconds 250",
            "}",
            "if (Get-Process -Id $ParentPid -ErrorAction SilentlyContinue) {",
            "  Show-UpdateError 'Timed out waiting for Clip Renamer to close before applying the update.'",
            "  exit 1",
            "}",
            "",
            "# 2. Verify companion EXEs are not still locked (e.g. clip-renamer-mcp.exe)",
            "$LockCandidates = @('ClipRenamer.exe', 'clip-renamer.exe', 'clip-renamer-mcp.exe')",
            "foreach ($bin in $LockCandidates) {",
            "  $p = Join-Path $TargetDir $bin",
            "  if (Test-Path -LiteralPath $p) {",
            "    $unlocked = $false",
            "    for ($attempt = 0; $attempt -lt 16; $attempt++) {",
            "      try {",
            "        $fs = [System.IO.File]::Open($p, 'Open', 'ReadWrite', 'None')",
            "        $fs.Close()",
            "        $unlocked = $true",
            "        break",
            "      } catch {",
            "        Start-Sleep -Milliseconds 250",
            "      }",
            "    }",
            "    if (-not $unlocked) {",
            "      $msg = \"Cannot update because '$bin' is still open in another program (such as an MCP client). Close it and try again.\"",
            "      Set-Content -LiteralPath $ErrorLog -Value $msg -Encoding UTF8",
            "      Show-UpdateError $msg",
            "      Start-Process -FilePath (Join-Path $TargetDir $ExeName) | Out-Null",
            "      exit 1",
            "    }",
            "  }",
            "}",
            "",
            "# 3. Back up replaceable top-level items (preserving portable.txt and data/)",
            "New-Item -ItemType Directory -Path $BackupDir -Force | Out-Null",
            "$MovedItems = @()",
            "try {",
            "  Get-ChildItem -LiteralPath $TargetDir -Force | Where-Object {",
            "    $_.Name -notin @('data', 'portable.txt', $BackupDir.Split('\\')[-1]) -and -not $_.Name.StartsWith('.update-backup-')",
            "  } | ForEach-Object {",
            "    $dest = Join-Path $BackupDir $_.Name",
            "    Move-Item -LiteralPath $_.FullName -Destination $dest -Force",
            "    $MovedItems += $_.Name",
            "  }",
            "  Get-ChildItem -LiteralPath $StagedRoot -Force | Where-Object {",
            "    $_.Name -notin @('data', 'portable.txt')",
            "  } | ForEach-Object {",
            "    Copy-Item -LiteralPath $_.FullName -Destination (Join-Path $TargetDir $_.Name) -Recurse -Force",
            "  }",
            "  Remove-Item -LiteralPath $BackupDir -Recurse -Force -ErrorAction SilentlyContinue",
            "} catch {",
            "  $errText = $_.Exception.Message",
            "  Set-Content -LiteralPath $ErrorLog -Value $errText -Encoding UTF8",
            "  # Roll back partial replacement",
            "  Get-ChildItem -LiteralPath $TargetDir -Force | Where-Object {",
            "    $_.Name -notin @('data', 'portable.txt') -and -not $_.Name.StartsWith('.update-backup-')",
            "  } | ForEach-Object {",
            "    Remove-Item -LiteralPath $_.FullName -Recurse -Force -ErrorAction SilentlyContinue",
            "  }",
            "  foreach ($name in $MovedItems) {",
            "    $src = Join-Path $BackupDir $name",
            "    if (Test-Path -LiteralPath $src) {",
            "      Move-Item -LiteralPath $src -Destination (Join-Path $TargetDir $name) -Force -ErrorAction SilentlyContinue",
            "    }",
            "  }",
            "  Remove-Item -LiteralPath $BackupDir -Recurse -Force -ErrorAction SilentlyContinue",
            "  Show-UpdateError \"Portable update failed and was rolled back cleanly.`n`n$errText\"",
            "  Start-Process -FilePath (Join-Path $TargetDir $ExeName) | Out-Null",
            "  exit 1",
            "}",
            "",
            "# 4. Launch updated ClipRenamer.exe and clean self",
            "Start-Process -FilePath (Join-Path $TargetDir $ExeName) | Out-Null",
            "Remove-Item -LiteralPath $PSCommandPath -Force -ErrorAction SilentlyContinue",
        ]
    )


class UpdaterService:
    """Coordinates release checks, SHA-256 verification, and update handoff (0 Qt)."""

    def __init__(
        self,
        transport: UpdateTransport,
        *,
        current_version: str = APP_VERSION,
        install_mode: InstallMode | None = None,
    ) -> None:
        self.transport = transport
        self.current_version = normalize_version(current_version)
        self.install_mode: InstallMode = install_mode or detect_install_mode()

    def check_for_updates(
        self,
        config: AppConfig,
        *,
        respect_skip: bool = True,
        now: datetime | None = None,
    ) -> UpdateCheckResult:
        """Query the latest stable GitHub Release and compare against `current_version`."""
        payload = self.transport.fetch_latest_release()
        release = parse_release_payload(payload)
        config.last_update_check_at = utc_now_iso(now)

        if release.draft or release.prerelease or not release.version:
            return UpdateCheckResult(
                current_version=self.current_version,
                latest_version=self.current_version,
                status="up_to_date",
                install_mode=self.install_mode,
                release=release,
                asset=None,
                checksum_asset=None,
            )

        asset, checksum_asset = select_assets_for_mode(release, self.install_mode)
        newer = is_newer_version(release.version, self.current_version)
        if not newer:
            status: UpdateStatus = "up_to_date"
        elif respect_skip and normalize_version(config.skipped_update_version) == release.version:
            status = "skipped"
        else:
            status = "update_available"

        return UpdateCheckResult(
            current_version=self.current_version,
            latest_version=release.version,
            status=status,
            install_mode=self.install_mode,
            release=release,
            asset=asset,
            checksum_asset=checksum_asset,
        )

    def download_and_verify(
        self,
        result: UpdateCheckResult,
        updates_dir: Path,
        *,
        on_progress: Callable[[int, int], None] | None = None,
        cancel_event: threading.Event | None = None,
    ) -> PreparedUpdate:
        """Download the update payload + SHA256SUMS.txt, verify hash, and extract if portable."""
        if result.install_mode == "source":
            raise ExternalServiceError("Automatic binary updates are only available in packaged builds.")
        if result.asset is None:
            raise ExternalServiceError(
                f"Release v{result.latest_version} does not include an asset for {result.install_mode} mode."
            )
        if result.checksum_asset is None:
            raise ExternalServiceError(
                f"Release v{result.latest_version} is missing SHA256SUMS.txt checksum verification."
            )

        sums_text = self.transport.fetch_text(result.checksum_asset.download_url)
        sums = parse_sha256sums(sums_text)
        expected_hash = sums.get(result.asset.name)
        if not expected_hash:
            raise ExternalServiceError(f"Checksum entry for '{result.asset.name}' not found in SHA256SUMS.txt.")

        updates_dir.mkdir(parents=True, exist_ok=True)
        dest_path = updates_dir / result.asset.name
        part_path = updates_dir / f".{result.asset.name}.part"
        if part_path.exists():
            part_path.unlink()

        try:
            self.transport.download_file(
                result.asset.download_url,
                part_path,
                on_progress=on_progress,
                cancel_event=cancel_event,
            )
            if cancel_event is not None and cancel_event.is_set():
                raise ExternalServiceError("Update download cancelled.")
            if not verify_file_sha256(part_path, expected_hash):
                raise ExternalServiceError(
                    f"SHA-256 verification failed for {result.asset.name}. File may be corrupted or tampered with."
                )
            os.replace(part_path, dest_path)
        except Exception:
            with contextlib.suppress(OSError):
                part_path.unlink()
            with contextlib.suppress(OSError):
                dest_path.unlink()
            raise

        staged_dir: Path | None = None
        if result.install_mode == "portable":
            stage_root = updates_dir / f"stage-{result.latest_version}"
            staged_dir = extract_portable_zip(dest_path, stage_root)

        return PreparedUpdate(
            version=result.latest_version,
            install_mode=result.install_mode,
            download_path=dest_path,
            sha256=expected_hash,
            staged_dir=staged_dir,
        )

    def launch_prepared_update(
        self,
        prepared: PreparedUpdate,
        *,
        executable_path: Path | None = None,
        parent_pid: int | None = None,
    ) -> None:
        """Spawn the verified installer or detached portable swap helper immediately before app exit."""
        creationflags = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        if prepared.install_mode == "installer":
            subprocess.Popen(
                [
                    str(prepared.download_path),
                    "/SP-",
                    "/SILENT",
                    "/CLOSEAPPLICATIONS",
                    "/RESTARTAPPLICATIONS",
                ],
                close_fds=True,
                creationflags=creationflags,
            )
            return

        if prepared.install_mode == "portable":
            if prepared.staged_dir is None:
                raise ExternalServiceError("Portable update staging directory is missing.")
            exe = (executable_path or Path(sys.executable)).resolve()
            pid = parent_pid or os.getpid()
            script_text = build_portable_updater_script(
                parent_pid=pid,
                target_dir=exe.parent,
                staged_root=prepared.staged_dir,
                exe_name=exe.name,
            )
            script_path = Path(tempfile.gettempdir()) / f"clip-renamer-updater-{pid}.ps1"
            script_path.write_text(script_text, encoding="utf-8")
            subprocess.Popen(
                [
                    "powershell.exe",
                    "-NoProfile",
                    "-ExecutionPolicy",
                    "Bypass",
                    "-WindowStyle",
                    "Hidden",
                    "-File",
                    str(script_path),
                ],
                close_fds=True,
                creationflags=creationflags | getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            return

        raise ExternalServiceError("Cannot auto-install from source mode.")
