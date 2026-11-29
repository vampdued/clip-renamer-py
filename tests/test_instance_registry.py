"""tests/test_instance_registry.py — Phase 1: instance registry lifecycle.

Covers: register/list/unregister round-trip, stale-PID reaping (POSIX and
the Windows ctypes path via a fake kernel32 at the shared probe's seam —
``project_store._pid_alive``, which the registry delegates to since the
PID-liveness dedupe), corrupt-file handling, the control-plane instance
resolver, the instances.list MCP tool, and the list-instances CLI verb.
"""

import json
import os
import time

import pytest

import ctypes
from unittest.mock import Mock

import instance_registry
import project_store
from clip_mcp.server import tool_instances_list
from control_plane import (
    ACTOR_CLI,
    NotFoundError,
    build_control_plane,
    op_instances_list,
    resolve_instance_plane,
)
from data_directory import DataDirectory
from instance_registry import (
    get_instance,
    instances_dir,
    is_pid_alive,
    list_instances,
    register_instance,
    unregister_instance,
)


@pytest.fixture
def registry_home(tmp_path, monkeypatch):
    """Point the well-known registry root at a throwaway dir."""
    home = tmp_path / "xdg"
    home.mkdir()
    monkeypatch.setenv("XDG_DATA_HOME", str(home))
    monkeypatch.setenv("APPDATA", str(home))
    return home


def _dead_pid() -> int:
    """A PID that is (almost certainly) not a live process."""
    for pid in range(60000, 65000):
        if not is_pid_alive(pid, 0):
            return pid
    pytest.skip("could not find a dead PID for the reaping test")


def _write_fake_entry(instance_id: str, pid: int, data_dir: str, started_at: float) -> None:
    directory = instances_dir()
    directory.mkdir(parents=True, exist_ok=True)
    payload = {
        "instance_id": instance_id,
        "pid": pid,
        "data_dir": data_dir,
        "started_at": started_at,
        "argv_label": "test",
        "snapshot_port": None,
        "snapshot_token": None,
    }
    (directory / f"{instance_id}.json").write_text(json.dumps(payload), encoding="utf-8")


# --- register / list / unregister -------------------------------------------


def test_register_list_unregister_roundtrip(registry_home):
    data = registry_home / "data"
    instance_id = register_instance(data_dir=data, argv_label="rename_app.py")

    path = instances_dir() / f"{instance_id}.json"
    assert path.is_file()
    payload = json.loads(path.read_text(encoding="utf-8"))
    assert payload["pid"] == os.getpid()
    assert payload["data_dir"] == os.path.abspath(str(data))
    assert payload["argv_label"] == "rename_app.py"
    # Phase 3 fields exist in the schema already, null until wired.
    assert payload["snapshot_port"] is None
    assert payload["snapshot_token"] is None

    listed = list_instances()
    assert len(listed) == 1
    entry = listed[0]
    assert entry["instance_id"] == instance_id
    assert entry["pid"] == os.getpid()
    assert entry["data_dir"] == os.path.abspath(str(data))
    assert entry["alive"] is True

    assert unregister_instance(instance_id) is True
    assert not path.exists()
    assert list_instances() == []


def test_unregister_unknown_id_is_quiet(registry_home):
    assert unregister_instance("12345-67890") is False
    assert unregister_instance("not-an-id") is False


def test_get_instance_returns_live_entry(registry_home):
    data = registry_home / "data"
    instance_id = register_instance(data_dir=data)
    entry = get_instance(instance_id)
    assert entry is not None
    assert entry["pid"] == os.getpid()
    unregister_instance(instance_id)


def test_get_instance_unknown_returns_none(registry_home):
    assert get_instance("424242-1") is None


# --- reaping -----------------------------------------------------------------


def test_list_reaps_dead_pid(registry_home):
    dead = _dead_pid()
    _write_fake_entry("424242-1700000000", dead, "/tmp/nowhere", time.time())
    path = instances_dir() / "424242-1700000000.json"
    assert path.is_file()

    assert list_instances() == []
    assert not path.exists(), "stale entry must be reaped on list"


def test_get_instance_reaps_stale_entry(registry_home):
    dead = _dead_pid()
    _write_fake_entry("434343-1700000000", dead, "/tmp/nowhere", time.time())
    path = instances_dir() / "434343-1700000000.json"

    assert get_instance("434343-1700000000") is None
    assert not path.exists()


def test_list_skips_corrupt_file_without_deleting(registry_home):
    directory = instances_dir()
    directory.mkdir(parents=True, exist_ok=True)
    bad = directory / "garbage.json"
    bad.write_text("{not valid json", encoding="utf-8")
    misshapen = directory / "misshapen.json"
    misshapen.write_text(json.dumps({"hello": "world"}), encoding="utf-8")

    assert list_instances() == []
    # The reaper only deletes files it could parse and verify as stale.
    assert bad.is_file()
    assert misshapen.is_file()


# --- POSIX liveness ------------------------------------------------------------


@pytest.mark.skipif(os.name == "nt", reason="POSIX PID liveness; Windows uses creation-time matching")
def test_posix_liveness_of_own_and_dead_pid():
    assert is_pid_alive(os.getpid(), time.time()) is True
    assert is_pid_alive(_dead_pid(), time.time()) is False


# --- Windows liveness via a fake kernel32 --------------------------------------
#
# DEDUPE ADAPTATION: the registry no longer carries its own Windows probe —
# ``is_pid_alive`` delegates to ``project_store._pid_alive`` (the one shared
# implementation). These tests therefore drive the shared probe directly,
# faking kernel32 at the same ``ctypes.WinDLL`` seam the project_store tests
# use, and pass creation times as FILETIME ticks (the probe's currency);
# the registry's epoch->ticks adapter has its own test below.


def _ticks(epoch: float) -> int:
    return round((epoch + 11_644_473_600) * 10_000_000)


def _fake_kernel32(*, handle=4242, exit_code=259, created_filetime=None):
    kernel32 = Mock()
    kernel32.OpenProcess.return_value = handle

    def _get_exit_code(_handle, pointer):
        pointer._obj.value = exit_code
        return 1

    kernel32.GetExitCodeProcess.side_effect = _get_exit_code

    def _get_process_times(_handle, creation_pointer, *_ignored):
        if created_filetime is None:
            return 0
        creation_pointer._obj.dwLowDateTime = created_filetime & 0xFFFFFFFF
        creation_pointer._obj.dwHighDateTime = (created_filetime >> 32) & 0xFFFFFFFF
        return 1

    kernel32.GetProcessTimes.side_effect = _get_process_times
    kernel32.CloseHandle.return_value = 1
    return kernel32


def _use_fake_kernel32(monkeypatch, kernel32, *, last_error=0):
    monkeypatch.setattr(ctypes, "WinDLL", lambda *_args, **_kwargs: kernel32, raising=False)
    monkeypatch.setattr(ctypes, "get_last_error", lambda: last_error, raising=False)


def test_windows_live_pid_with_matching_creation_time_is_kept(monkeypatch):
    fake = _fake_kernel32(created_filetime=_ticks(1_700_000_000.0))
    _use_fake_kernel32(monkeypatch, fake)
    assert project_store._windows_pid_alive(4242, _ticks(1_700_000_000.0)) is True
    # Within the 1s tolerance.
    assert project_store._windows_pid_alive(4242, _ticks(1_700_000_000.5)) is True
    assert fake.CloseHandle.call_count == 2


def test_windows_recycled_pid_is_reaped_despite_live_pid(monkeypatch):
    """The PID is live but belongs to a *different* process: creation time
    mismatch must reap the stale entry, not report it alive."""
    fake = _fake_kernel32(created_filetime=_ticks(1_700_003_600.0))  # same PID, started an hour later
    _use_fake_kernel32(monkeypatch, fake)
    assert project_store._windows_pid_alive(4242, _ticks(1_700_000_000.0)) is False


def test_windows_dead_pid_is_reaped(monkeypatch):
    fake = _fake_kernel32(handle=0)
    _use_fake_kernel32(monkeypatch, fake, last_error=87)  # ERROR_INVALID_PARAMETER: no such process
    assert project_store._windows_pid_alive(4242, _ticks(1_700_000_000.0)) is False


def test_windows_access_denied_counts_as_alive(monkeypatch):
    """UNIFICATION FLIP: under the registry's old private probe, a failed
    OpenProcess read as dead. The shared probe follows main-lineage
    semantics — ERROR_ACCESS_DENIED means the process exists — so it reads
    ALIVE. (A protected live GUI must never be reaped as stale.)"""
    fake = _fake_kernel32(handle=0)
    _use_fake_kernel32(monkeypatch, fake, last_error=5)  # ERROR_ACCESS_DENIED
    assert project_store._windows_pid_alive(4242, _ticks(1_700_000_000.0)) is True


def test_windows_exited_process_is_reaped(monkeypatch):
    fake = _fake_kernel32(exit_code=1)  # GetExitCodeProcess reports an exited process
    _use_fake_kernel32(monkeypatch, fake)
    assert project_store._windows_pid_alive(4242, _ticks(1_700_000_000.0)) is False


def test_registry_adapter_converts_epoch_to_filetime_ticks(monkeypatch):
    """The dedupe boundary: is_pid_alive(pid, epoch) must hand the shared
    probe the same instant expressed in FILETIME ticks."""
    seen = {}

    def fake_probe(pid, created_filetime=None):
        seen["pid"] = pid
        seen["ticks"] = created_filetime
        return True

    monkeypatch.setattr(project_store, "_pid_alive", fake_probe)
    assert is_pid_alive(4242, 1_700_000_000.25) is True
    assert seen == {"pid": 4242, "ticks": _ticks(1_700_000_000.25)}


def test_list_reaps_entry_with_recycled_windows_pid(registry_home, monkeypatch):
    """End-to-end: a stale entry whose PID was recycled on Windows is reaped
    by list_instances() when the creation time no longer matches.

    The platform dispatch (``os.name == "nt"``) is Windows-only, so the
    registry's is_pid_alive is pointed at the shared Windows probe running
    against a fake kernel32 — the same reaping path, one seam down.
    """
    fake = _fake_kernel32(created_filetime=_ticks(1_700_003_600.0))
    _use_fake_kernel32(monkeypatch, fake)
    monkeypatch.setattr(
        instance_registry,
        "is_pid_alive",
        lambda pid, started_at: project_store._windows_pid_alive(pid, _ticks(started_at)),
    )
    _write_fake_entry("4242-1700000000", 4242, "/tmp/nowhere", 1_700_000_000.0)

    assert list_instances() == []
    assert not (instances_dir() / "4242-1700000000.json").exists()


# --- control-plane resolver ----------------------------------------------------


@pytest.fixture
def two_planes(tmp_path, registry_home):
    dir_a = tmp_path / "a"
    dir_b = tmp_path / "b"
    dir_a.mkdir()
    dir_b.mkdir()
    cp = build_control_plane(data_dir=str(dir_a), actor=ACTOR_CLI)
    yield cp, dir_a, dir_b
    cp.db.close()


def test_resolve_instance_plane_defaults_to_own_data_dir(two_planes):
    cp, _dir_a, _dir_b = two_planes
    assert resolve_instance_plane(cp, None) is cp


def test_resolve_instance_plane_reroots_to_target(two_planes):
    cp, _dir_a, dir_b = two_planes
    instance_id = register_instance(data_dir=dir_b, argv_label="gui")
    try:
        plane = resolve_instance_plane(cp, instance_id)
        try:
            assert os.path.abspath(str(plane.data_dir.root)) == os.path.abspath(str(dir_b))
            assert plane.instance_id == instance_id
            assert plane.actor == ACTOR_CLI
            assert plane.read_only == cp.read_only
        finally:
            plane.db.close()
    finally:
        unregister_instance(instance_id)


def test_resolve_instance_plane_same_dir_keeps_plane(two_planes):
    cp, dir_a, _dir_b = two_planes
    instance_id = register_instance(data_dir=dir_a, argv_label="gui")
    try:
        plane = resolve_instance_plane(cp, instance_id)
        assert os.path.abspath(str(plane.data_dir.root)) == os.path.abspath(str(cp.data_dir.root))
        assert plane.instance_id == instance_id
    finally:
        unregister_instance(instance_id)


def test_resolve_instance_plane_unknown_id_raises(two_planes):
    cp, _dir_a, _dir_b = two_planes
    with pytest.raises(NotFoundError):
        resolve_instance_plane(cp, "424242-1700000000")


def test_resolve_instance_plane_stale_id_raises_and_reaps(two_planes, registry_home):
    cp, _dir_a, _dir_b = two_planes
    dead = _dead_pid()
    _write_fake_entry("454545-1700000000", dead, "/tmp/nowhere", time.time())
    with pytest.raises(NotFoundError):
        resolve_instance_plane(cp, "454545-1700000000")
    assert not (instances_dir() / "454545-1700000000.json").exists()


# --- MCP tool + CLI --------------------------------------------------------------


def _loads(text):
    return json.loads(text)


def test_tool_instances_list(two_planes, registry_home):
    cp, _dir_a, dir_b = two_planes
    instance_id = register_instance(data_dir=dir_b, argv_label="gui")
    try:
        payload = _loads(tool_instances_list(cp))
        assert len(payload["instances"]) == 1
        entry = payload["instances"][0]
        assert entry["instance_id"] == instance_id
        assert entry["pid"] == os.getpid()
        assert entry["alive"] is True
    finally:
        unregister_instance(instance_id)


def test_tool_instances_list_empty(registry_home, two_planes):
    cp, _dir_a, _dir_b = two_planes
    payload = _loads(tool_instances_list(cp))
    assert payload["instances"] == []
    # Merged contract (Issue #2 Tier 1): every payload also carries the
    # effective data_dir stamp — the server's own dir for instances.list.
    assert payload["data_dir"] == str(cp.data_dir.root)


def test_cli_list_instances(tmp_path, registry_home, capsys):
    from cli.__main__ import main as cli_main

    data = tmp_path / "data"
    data.mkdir()
    instance_id = register_instance(data_dir=data, argv_label="gui")
    try:
        code = cli_main(["--data-dir", str(data), "list-instances"])
        out = capsys.readouterr()
        assert code == 0
        payload = json.loads(out.out)
        assert len(payload["instances"]) == 1
        assert payload["instances"][0]["instance_id"] == instance_id
    finally:
        unregister_instance(instance_id)


def test_op_instances_list_shape(two_planes, registry_home):
    cp, _dir_a, _dir_b = two_planes
    assert op_instances_list(cp) == {"instances": []}


# --- GUI wiring ------------------------------------------------------------------


def test_register_gui_instance_wiring(registry_home, monkeypatch):
    """rename_app's startup helper registers the process and hooks clean
    shutdown via aboutToQuit (best-effort: never raises)."""
    from PySide6.QtWidgets import QApplication

    import rename_app

    monkeypatch.setenv("XDG_DATA_HOME", str(registry_home))
    app = QApplication.instance()
    assert app is not None
    data_dir = DataDirectory(registry_home / "gui-data")

    instance_id = rename_app._register_gui_instance(app, data_dir)
    try:
        assert instance_id
        assert (instances_dir() / f"{instance_id}.json").is_file()
    finally:
        unregister_instance(instance_id)


def test_portable_gui_discovered_by_default_mode_mcp(tmp_path, registry_home):
    """A GUI running in Portable Mode writes its beacon to the shared registry
    so a default-mode MCP/CLI process discovers it via list_instances()."""
    from data_directory import PORTABLE_DATA_DIRNAME, reset_data_directory, set_data_directory

    portable_root = tmp_path / "usb" / PORTABLE_DATA_DIRNAME
    portable_root.mkdir(parents=True)
    set_data_directory(DataDirectory(portable_root, mode="portable"))
    iid = register_instance(data_dir=portable_root, argv_label="ClipRenamer.exe")
    try:
        # Simulate default-mode MCP process (no portable marker)
        reset_data_directory()
        set_data_directory(DataDirectory(registry_home / "default_data", mode="default"))
        found = [e for e in list_instances() if e["instance_id"] == iid]
        assert len(found) == 1
        assert os.path.abspath(found[0]["data_dir"]) == os.path.abspath(str(portable_root))
    finally:
        unregister_instance(iid)
        reset_data_directory()
