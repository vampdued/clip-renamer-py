"""tests/test_instance_registry.py — Phase 1: instance registry lifecycle.

Covers: register/list/unregister round-trip, stale-PID reaping (POSIX and
the Windows ctypes path via a fake kernel32 — Windows-only code is guarded
by os.name == "nt" in production and never executes here), corrupt-file
handling, the control-plane instance resolver, the instances.list MCP tool,
and the list-instances CLI verb.
"""

import json
import os
import time

import pytest

import instance_registry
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
    _is_pid_alive_posix,
    _is_pid_alive_windows,
    _windows_process_creation_epoch,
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
    return home


def _dead_pid() -> int:
    """A PID that is (almost certainly) not a live process."""
    for pid in range(60000, 65000):
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return pid
        except OSError:
            continue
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


def test_posix_liveness_of_own_and_dead_pid():
    assert _is_pid_alive_posix(os.getpid()) is True
    assert _is_pid_alive_posix(_dead_pid()) is False
    assert is_pid_alive(os.getpid(), time.time()) is True


# --- Windows liveness via a fake kernel32 --------------------------------------
#
# Production gates the real ctypes path behind os.name == "nt"; here the fake
# is injected directly, so these tests run on Linux.


def _epoch_to_filetime(epoch: float) -> tuple:
    total = int((epoch + 11_644_473_600) * 10_000_000)
    return (total >> 32) & 0xFFFFFFFF, total & 0xFFFFFFFF


class FakeKernel32:
    """Test double for the kernel32 subset the liveness check uses.

    ``table`` maps pid -> creation epoch (float) for live processes, or None
    for a PID whose process has exited. A PID absent from the table behaves
    like OpenProcess failing (dead / inaccessible).
    """

    STILL_ACTIVE = 259

    def __init__(self, table):
        self.table = dict(table)
        self.closed = []

    def OpenProcess(self, access, inherit, pid):
        return pid if pid in self.table else 0

    def GetExitCodeProcess(self, handle, exit_ptr):
        exit_ptr.contents.value = self.STILL_ACTIVE if self.table.get(handle) is not None else 1
        return True

    def GetProcessTimes(self, handle, creation_ptr, _e, _k, _u):
        creation = self.table.get(handle)
        if creation is None:
            return False
        high, low = _epoch_to_filetime(creation)
        creation_ptr.contents.dwHighDateTime = high
        creation_ptr.contents.dwLowDateTime = low
        return True

    def CloseHandle(self, handle):
        self.closed.append(handle)
        return True


def test_windows_live_pid_with_matching_creation_time_is_kept():
    fake = FakeKernel32({4242: 1_700_000_000.0})
    assert _is_pid_alive_windows(4242, 1_700_000_000.0, kernel32=fake) is True
    # Within the 1s tolerance.
    assert _is_pid_alive_windows(4242, 1_700_000_000.5, kernel32=fake) is True
    assert fake.closed == [4242, 4242]


def test_windows_recycled_pid_is_reaped_despite_live_pid():
    """The PID is live but belongs to a *different* process: creation time
    mismatch must reap the stale entry, not report it alive."""
    fake = FakeKernel32({4242: 1_700_003_600.0})  # same PID, started an hour later
    assert _is_pid_alive_windows(4242, 1_700_000_000.0, kernel32=fake) is False


def test_windows_dead_pid_is_reaped():
    fake = FakeKernel32({})
    assert _is_pid_alive_windows(4242, 1_700_000_000.0, kernel32=fake) is False


def test_windows_exited_process_is_reaped():
    fake = FakeKernel32({4242: None})
    assert _is_pid_alive_windows(4242, 1_700_000_000.0, kernel32=fake) is False


def test_windows_creation_epoch_roundtrip():
    fake = FakeKernel32({4242: 1_700_000_000.25})
    assert _windows_process_creation_epoch(4242, kernel32=fake) == pytest.approx(1_700_000_000.25, abs=1e-4)
    assert _windows_process_creation_epoch(9999, kernel32=fake) is None


def test_list_reaps_entry_with_recycled_windows_pid(registry_home, monkeypatch):
    """End-to-end: a stale entry whose PID was recycled on Windows is reaped
    by list_instances() when the creation time no longer matches.

    The platform dispatch (``os.name == "nt"``) is Windows-only and not
    patchable on Linux without breaking ``pathlib``; instead the reaping path
    is exercised with the real Windows check logic against a fake kernel32.
    """
    real_windows_check = instance_registry._is_pid_alive_windows
    fake = FakeKernel32({4242: 1_700_003_600.0})
    monkeypatch.setattr(
        instance_registry,
        "is_pid_alive",
        lambda pid, started_at: real_windows_check(pid, started_at, kernel32=fake),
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
