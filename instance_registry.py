"""instance_registry.py — Shared registry of live GUI instances.

Each running GUI registers one JSON file under ``<default_root>/instances/``::

    {pid, data_dir, started_at, argv_label, snapshot_port, snapshot_token}

The registry is the MCP/CLI's way to discover live GUIs: which processes are
running, which Data Directory each one owns, and (from Phase 3) where to reach
its read-only snapshot endpoint. Files are written on GUI startup and removed
on clean shutdown; anything left behind — a hard-killed GUI never runs its
shutdown hook — is reaped on the next ``list_instances()`` / ``get_instance()``
by a PID-liveness check.

Windows PID liveness delegates to ``project_store._pid_alive`` — the ONE
liveness implementation in the headless layer, shared with the project
recovery-sidecar probe (deduplicated when this lineage landed on main;
Issue #4). Its rules (review-verified — do not "simplify"):

- Never ``os.waitpid`` (children only on Windows) and never ``os.kill`` on
  Windows (it would TerminateProcess the probe target).
- Windows aggressively recycles PIDs, so a live PID alone proves nothing:
  the process creation time must match the recorded value (registry
  ``started_at``, converted from epoch seconds to FILETIME ticks at this
  module's boundary) within 1 second, or the entry is stale.
- A failed ``OpenProcess`` with ERROR_ACCESS_DENIED counts as ALIVE (the
  process exists; we just may not query it) — main-lineage semantics.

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

import project_store
from data_directory import default_root

logger = logging.getLogger(__name__)

#: Subdirectory of the per-user default root holding one JSON file per GUI.
INSTANCES_DIRNAME = "instances"

#: Seconds between the Windows FILETIME epoch (1601-01-01) and the Unix epoch.
_FILETIME_EPOCH_DELTA_S = 11_644_473_600
#: 100-nanosecond intervals per second (FILETIME resolution).
_FILETIME_UNITS_PER_S = 10_000_000

#: Instance ids are always ``<pid>-<started_at seconds>``; anything else is
#: rejected before it can become a filename (path-traversal guard).
_INSTANCE_ID_RE = re.compile(r"^[0-9]+-[0-9]+$")


def instances_dir(data_dir: Optional[Union[str, Path]] = None) -> Path:
    """The registry directory: <data_dir>/instances/ for portable data dirs, else <default_root>/instances/."""
    if data_dir is not None:
        p = Path(data_dir)
        from data_directory import LEGACY_PORTABLE_MARKER, PORTABLE_DATA_DIRNAME, PORTABLE_MARKER_TXT

        if (
            p.name == PORTABLE_DATA_DIRNAME
            or (p.parent / PORTABLE_MARKER_TXT).is_file()
            or (p.parent / LEGACY_PORTABLE_MARKER).is_file()
        ):
            return p / INSTANCES_DIRNAME
    try:
        from data_directory import get_data_directory

        dd = get_data_directory()
        if dd.mode == "portable":
            return dd.file(INSTANCES_DIRNAME)
    except Exception:
        pass
    return default_root() / INSTANCES_DIRNAME


def _registry_search_dirs() -> List[Path]:
    dirs = [default_root() / INSTANCES_DIRNAME]
    try:
        from data_directory import get_data_directory

        dd = get_data_directory()
        if dd.mode == "portable":
            pdir = dd.file(INSTANCES_DIRNAME)
            if pdir not in dirs:
                dirs.insert(0, pdir)
    except Exception:
        pass
    return dirs


def _check_instance_id(instance_id: str) -> str:
    if not _INSTANCE_ID_RE.match(instance_id or ""):
        raise ValueError(f"Invalid instance_id {instance_id!r}: expected '<pid>-<epoch>'.")
    return instance_id


def _entry_path(instance_id: str) -> Path:
    checked = _check_instance_id(instance_id)
    filename = f"{checked}.json"
    for d in _registry_search_dirs():
        candidate = d / filename
        if candidate.is_file():
            return candidate
    return instances_dir() / filename


# ---------------------------------------------------------------------------
# Windows process liveness — delegated to project_store (the shared probe)
# ---------------------------------------------------------------------------


def _epoch_to_filetime_ticks(epoch_seconds: float) -> int:
    """Registry currency (Unix epoch seconds) -> FILETIME ticks (100ns since 1601)."""
    return round((float(epoch_seconds) + _FILETIME_EPOCH_DELTA_S) * _FILETIME_UNITS_PER_S)


def _filetime_ticks_to_epoch(ticks: int) -> float:
    """FILETIME ticks -> Unix epoch seconds (inverse of the adapter above)."""
    return ticks / _FILETIME_UNITS_PER_S - _FILETIME_EPOCH_DELTA_S


def is_pid_alive(pid: int, started_at: float) -> bool:
    """Whether ``pid`` is a live process that started at ``started_at``.

    Thin adapter over ``project_store._pid_alive``: the registry records
    ``started_at`` as Unix epoch seconds; the shared probe speaks raw
    FILETIME ticks. The registry's on-disk format and instance-id shape are
    unchanged by the unification.
    """
    return project_store._pid_alive(pid, _epoch_to_filetime_ticks(started_at))


def _current_process_start_epoch() -> float:
    """This process's creation time as a Unix epoch.

    On Windows this is the exact ``GetProcessTimes`` creation time (via the
    shared probe's own-process helper), so the reaper's 1-second tolerance
    compares like with like. Any failure falls back to "now" — registration
    must never break GUI startup.
    """
    try:
        ticks = project_store._own_process_created_filetime()
    except Exception as exc:
        logger.warning("Could not read own process creation time: %s", exc)
        ticks = None
    if ticks is not None:
        return _filetime_ticks_to_epoch(ticks)
    return time.time()


# ---------------------------------------------------------------------------
# Registry read/write
# ---------------------------------------------------------------------------


def _write_entry(instance_id: str, payload: Dict[str, Any]) -> Path:
    """Atomically write one registry file (tmp + os.replace)."""
    target_data_dir = payload.get("data_dir")
    directory = instances_dir(data_dir=target_data_dir)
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
    seen_ids: set[str] = set()
    live: List[Dict[str, Any]] = []
    for directory in _registry_search_dirs():
        if not directory.is_dir():
            continue
        for path in sorted(directory.glob("*.json")):
            payload = _read_entry(path)
            if payload is None:
                continue
            if not _reap_if_stale(path, payload):
                continue
            inst_id = payload.get("instance_id") or path.stem
            if inst_id in seen_ids:
                continue
            seen_ids.add(inst_id)
            live.append(
                {
                    "instance_id": inst_id,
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
