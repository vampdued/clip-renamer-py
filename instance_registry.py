"""instance_registry.py — Shared registry of live GUI instances.

Each running GUI registers one JSON file under ``<default_root>/instances/``::

    {pid, data_dir, started_at, argv_label, snapshot_port, snapshot_token}

The registry is the MCP/CLI's way to discover live GUIs: which processes are
running, which Data Directory each one owns, and (from Phase 3) where to reach
its read-only snapshot endpoint. Files are written on GUI startup and removed
on clean shutdown; anything left behind — a hard-killed GUI never runs its
shutdown hook — is reaped on the next ``list_instances()`` / ``get_instance()``
by a PID-liveness check.

Windows PID liveness (the review-verified rule — do not "simplify" this):

- Do NOT use ``os.waitpid``: on Windows it only works for child processes and
  raises ``ChildProcessError`` on sibling GUI processes.
- Do NOT shell out to ``tasklist.exe``: 150-400ms per check, console-handle
  hazards, and it scales poorly across many stale files.
- Windows aggressively recycles PIDs, so a live PID alone proves nothing.
- Use ``ctypes.windll.kernel32`` (stdlib, sub-millisecond, guarded so it only
  ever runs on Windows): ``OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION)``
  -> ``GetExitCodeProcess`` must return ``STILL_ACTIVE`` (259) ->
  ``GetProcessTimes`` creation time must match the registry's ``started_at``
  within 1 second. All three, or the entry is stale.

On POSIX the check is ``os.kill(pid, 0)`` (``EPERM`` counts as alive).
``started_at`` is informational there.

Stdlib only, no Qt — this module must import cleanly in headless processes.
"""

from __future__ import annotations

import json
import logging
import os
import re
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Union

from data_directory import default_root

logger = logging.getLogger(__name__)

#: Subdirectory of the per-user default root holding one JSON file per GUI.
INSTANCES_DIRNAME = "instances"

#: Access right for OpenProcess: enough to query exit code + times, nothing more.
_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
#: GetExitCodeProcess value for a process that has not exited.
_STILL_ACTIVE = 259
#: Registry started_at vs GetProcessTimes creation-time match tolerance.
_CREATION_TIME_TOLERANCE_S = 1.0
#: Seconds between the Windows FILETIME epoch (1601-01-01) and the Unix epoch.
_FILETIME_EPOCH_DELTA_S = 11_644_473_600
#: 100-nanosecond intervals per second (FILETIME resolution).
_FILETIME_UNITS_PER_S = 10_000_000

#: Instance ids are always ``<pid>-<started_at seconds>``; anything else is
#: rejected before it can become a filename (path-traversal guard).
_INSTANCE_ID_RE = re.compile(r"^[0-9]+-[0-9]+$")


def instances_dir() -> Path:
    """The well-known registry directory: ``<default_root>/instances/``.

    Deliberately the *default* root, not the process's Data Directory: two
    GUIs on two different data dirs (and an MCP on a third) must all find the
    same registry.
    """
    return default_root() / INSTANCES_DIRNAME


def _check_instance_id(instance_id: str) -> str:
    if not _INSTANCE_ID_RE.match(instance_id or ""):
        raise ValueError(f"Invalid instance_id {instance_id!r}: expected '<pid>-<epoch>'.")
    return instance_id


def _entry_path(instance_id: str) -> Path:
    return instances_dir() / f"{_check_instance_id(instance_id)}.json"


# ---------------------------------------------------------------------------
# Windows process liveness (ctypes; never runs on other platforms)
# ---------------------------------------------------------------------------


def _filetime_to_epoch(high: int, low: int) -> float:
    """Convert a Windows FILETIME (100ns ticks since 1601-01-01) to Unix epoch."""
    return ((high << 32) | low) / _FILETIME_UNITS_PER_S - _FILETIME_EPOCH_DELTA_S


def _real_kernel32():
    """The real kernel32 with argtypes/restype set. Windows only."""
    import ctypes
    from ctypes import wintypes

    kernel32 = ctypes.windll.kernel32
    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
    kernel32.GetExitCodeProcess.restype = wintypes.BOOL
    kernel32.GetProcessTimes.argtypes = [wintypes.HANDLE] + [ctypes.POINTER(wintypes.FILETIME)] * 4
    kernel32.GetProcessTimes.restype = wintypes.BOOL
    kernel32.GetCurrentProcess.argtypes = []
    kernel32.GetCurrentProcess.restype = wintypes.HANDLE
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.CloseHandle.restype = wintypes.BOOL
    return kernel32


def _windows_process_creation_epoch(pid: int, kernel32=None) -> Optional[float]:
    """Creation time (Unix epoch) of a *verifiably live* Windows process.

    Returns ``None`` when the PID is dead, inaccessible, or already exited.
    ``kernel32`` is an injection point for tests (a fake on non-Windows);
    production always passes ``None`` and gets the real thing.
    """
    import ctypes
    from ctypes import wintypes

    if kernel32 is None:
        kernel32 = _real_kernel32()
    handle = kernel32.OpenProcess(_PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        return None
    try:
        exit_code = wintypes.DWORD()
        if not kernel32.GetExitCodeProcess(handle, ctypes.pointer(exit_code)):
            return None
        if exit_code.value != _STILL_ACTIVE:
            return None
        creation = wintypes.FILETIME()
        pad = [wintypes.FILETIME() for _ in range(3)]
        if not kernel32.GetProcessTimes(
            handle,
            ctypes.pointer(creation),
            ctypes.pointer(pad[0]),
            ctypes.pointer(pad[1]),
            ctypes.pointer(pad[2]),
        ):
            return None
        return _filetime_to_epoch(creation.dwHighDateTime, creation.dwLowDateTime)
    finally:
        try:
            kernel32.CloseHandle(handle)
        except Exception:
            pass


def _is_pid_alive_windows(pid: int, started_at: float, kernel32=None) -> bool:
    """Windows liveness: live PID *and* creation time matching the registry.

    The creation-time match is what defeats PID recycling: a new process that
    reused the PID has a different creation time, so the stale entry is reaped
    instead of being mistaken for the live GUI.
    """
    creation = _windows_process_creation_epoch(pid, kernel32=kernel32)
    if creation is None:
        return False
    return abs(creation - started_at) <= _CREATION_TIME_TOLERANCE_S


def _is_pid_alive_posix(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True  # a process we may not signal is still a live process
    except OSError:
        return False
    return True


def is_pid_alive(pid: int, started_at: float) -> bool:
    """Whether ``pid`` is a live process that started at ``started_at``."""
    if os.name == "nt":
        return _is_pid_alive_windows(pid, started_at)
    return _is_pid_alive_posix(pid)


def _current_process_start_epoch() -> float:
    """This process's creation time as a Unix epoch.

    On Windows this is the exact ``GetProcessTimes`` creation time, so the
    reaper's 1-second tolerance compares like with like. Any failure falls
    back to "now" — registration must never break GUI startup.
    """
    if os.name == "nt":
        try:
            import ctypes
            from ctypes import wintypes

            kernel32 = _real_kernel32()
            creation = wintypes.FILETIME()
            pad = [wintypes.FILETIME() for _ in range(3)]
            if kernel32.GetProcessTimes(
                kernel32.GetCurrentProcess(),
                ctypes.pointer(creation),
                ctypes.pointer(pad[0]),
                ctypes.pointer(pad[1]),
                ctypes.pointer(pad[2]),
            ):
                return _filetime_to_epoch(creation.dwHighDateTime, creation.dwLowDateTime)
        except Exception as exc:
            logger.warning("Could not read own process creation time: %s", exc)
    return time.time()


# ---------------------------------------------------------------------------
# Registry read/write
# ---------------------------------------------------------------------------


def _write_entry(instance_id: str, payload: Dict[str, Any]) -> Path:
    """Atomically write one registry file (tmp + os.replace)."""
    directory = instances_dir()
    directory.mkdir(parents=True, exist_ok=True)
    target = directory / f"{instance_id}.json"
    tmp = directory / f".{instance_id}.json.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2)
    os.replace(tmp, target)
    return target


def _read_entry(path: Path) -> Optional[Dict[str, Any]]:
    """Parse one registry file; ``None`` when missing, corrupt, or misshapen."""
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(payload, dict):
        return None
    if not isinstance(payload.get("pid"), int):
        return None
    if not isinstance(payload.get("started_at"), (int, float)):
        return None
    if not isinstance(payload.get("data_dir"), str):
        return None
    return payload


def register_instance(
    data_dir: Union[str, Path],
    argv_label: Optional[str] = None,
    snapshot_port: Optional[int] = None,
    snapshot_token: Optional[str] = None,
) -> str:
    """Register this GUI process; returns its instance_id.

    ``snapshot_port``/``snapshot_token`` are ``None`` until Phase 3 wires up
    the loopback snapshot listener — the keys exist in the schema already.
    Raises on I/O failure; callers (GUI startup) must treat this as
    best-effort and never let it break startup.
    """
    pid = os.getpid()
    started_at = _current_process_start_epoch()
    instance_id = f"{pid}-{int(started_at)}"
    payload = {
        "instance_id": instance_id,
        "pid": pid,
        "data_dir": os.path.abspath(str(data_dir)),
        "started_at": started_at,
        "argv_label": argv_label or "",
        "snapshot_port": snapshot_port,
        "snapshot_token": snapshot_token,
        "registered_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
    }
    _write_entry(instance_id, payload)
    logger.info("Registered GUI instance %s (data dir %s)", instance_id, payload["data_dir"])
    return instance_id


def unregister_instance(instance_id: str) -> bool:
    """Remove one registry file; ``True`` when a file was removed."""
    try:
        path = _entry_path(instance_id)
    except ValueError:
        return False
    try:
        removed = path.is_file()
        path.unlink(missing_ok=True)
        return removed
    except OSError as exc:
        logger.warning("Could not unregister instance %s: %s", instance_id, exc)
        return False


def _reap_if_stale(path: Path, payload: Dict[str, Any]) -> bool:
    """Delete the registry file when its PID check fails; returns liveness."""
    alive = is_pid_alive(payload["pid"], payload["started_at"])
    if not alive:
        try:
            path.unlink(missing_ok=True)
            logger.info("Reaped stale instance registry entry %s", path.name)
        except OSError as exc:
            logger.warning("Could not reap stale instance entry %s: %s", path.name, exc)
    return alive


def list_instances() -> List[Dict[str, Any]]:
    """Every live GUI instance, oldest first; stale entries are reaped.

    Corrupt or misshapen files are skipped but left alone — the reaper only
    deletes files it could parse and verify as stale.
    """
    directory = instances_dir()
    if not directory.is_dir():
        return []
    live: List[Dict[str, Any]] = []
    for path in sorted(directory.glob("*.json")):
        payload = _read_entry(path)
        if payload is None:
            continue
        if not _reap_if_stale(path, payload):
            continue
        live.append(
            {
                "instance_id": payload.get("instance_id") or path.stem,
                "pid": payload["pid"],
                "data_dir": payload["data_dir"],
                "started_at": payload["started_at"],
                "alive": True,
            }
        )
    live.sort(key=lambda entry: entry["started_at"])
    return live


def get_instance(instance_id: str) -> Optional[Dict[str, Any]]:
    """The registry entry for one instance_id, or ``None`` when unknown/stale.

    A stale entry is reaped as a side effect, so a second call never sees it.
    """
    try:
        path = _entry_path(instance_id)
    except ValueError:
        return None
    payload = _read_entry(path)
    if payload is None:
        return None
    if not _reap_if_stale(path, payload):
        return None
    return payload
