"""tests/test_single_instance_lock.py — Unit tests for Stage 1: single-instance locking & window activation."""

import os
import sys
from pathlib import Path

import pytest
from PySide6.QtCore import QLockFile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import instance_registry
from data_directory import DataDirectory
from rename_app import acquire_single_instance_lock
from snapshot_transport import (
    LOOPBACK_HOST,
    SnapshotError,
    SnapshotServer,
    send_activation,
)


@pytest.fixture
def isolated_env(tmp_path, monkeypatch):
    """Isolate shared instance registry and data dirs per test."""
    xdg = tmp_path / "xdg"
    xdg.mkdir()
    monkeypatch.setenv("XDG_DATA_HOME", str(xdg))
    yield tmp_path


def test_snapshot_server_activation_success():
    """SnapshotServer with on_activate answers 'token activate\\n' with {'status': 'activated'}."""
    activated = False

    def on_activate():
        nonlocal activated
        activated = True
        return {"status": "activated"}

    server = SnapshotServer(
        get_snapshot=lambda: {},
        on_activate=on_activate,
    )
    server.start()
    try:
        res = send_activation(LOOPBACK_HOST, server.port, server.token)
        assert res == {"status": "activated"}
        assert activated is True
    finally:
        server.stop()


def test_snapshot_server_activation_bad_token():
    """SnapshotServer rejects wrong token with bad_token error."""
    server = SnapshotServer(
        get_snapshot=lambda: {},
        on_activate=lambda: {"status": "activated"},
    )
    server.start()
    try:
        with pytest.raises(SnapshotError) as exc_info:
            send_activation(LOOPBACK_HOST, server.port, "wrong-token-value")
        assert exc_info.value.code == "bad_token"
    finally:
        server.stop()


def test_snapshot_server_activation_not_supported():
    """SnapshotServer without on_activate returns not_found error on activate request."""
    server = SnapshotServer(
        get_snapshot=lambda: {},
        on_activate=None,
    )
    server.start()
    try:
        with pytest.raises(SnapshotError) as exc_info:
            send_activation(LOOPBACK_HOST, server.port, server.token)
        assert exc_info.value.code == "not_found"
    finally:
        server.stop()


def test_acquire_single_instance_lock_primary_and_concurrent(isolated_env):
    """Primary instance acquires lock; distinct data_dirs can lock concurrently."""
    dir_a = DataDirectory(str(isolated_env / "dir_a")).ensure()
    dir_b = DataDirectory(str(isolated_env / "dir_b")).ensure()

    lock_a = acquire_single_instance_lock(dir_a)
    assert isinstance(lock_a, QLockFile)
    assert lock_a.isLocked()

    lock_b = acquire_single_instance_lock(dir_b)
    assert isinstance(lock_b, QLockFile)
    assert lock_b.isLocked()

    lock_a.unlock()
    lock_b.unlock()


def test_acquire_single_instance_lock_secondary_activates_primary(isolated_env):
    """Secondary launch on same data_dir finds live primary, activates it, and returns None."""
    data_dir = DataDirectory(str(isolated_env / "active_dir")).ensure()

    # Simulate primary instance running with a mock SnapshotServer
    activated = False

    def on_activate():
        nonlocal activated
        activated = True
        return {"status": "activated"}

    primary_server = SnapshotServer(
        get_snapshot=lambda: {},
        on_activate=on_activate,
    )
    primary_server.start()

    # Primary claims the lock
    primary_lock = QLockFile(os.path.join(data_dir.root, "gui.lock"))
    assert primary_lock.tryLock(0) is True

    # Register primary in instance registry
    instance_id = instance_registry.register_instance(
        data_dir=data_dir.root,
        argv_label="primary",
        snapshot_port=primary_server.port,
        snapshot_token=primary_server.token,
    )

    try:
        # Secondary process attempts to acquire lock for same data_dir
        secondary_result = acquire_single_instance_lock(data_dir)
        assert secondary_result is None
        assert activated is True
    finally:
        primary_server.stop()
        primary_lock.unlock()
        instance_registry.unregister_instance(instance_id)


def test_acquire_single_instance_lock_stale_recovery(isolated_env):
    """If lock exists but registered port is unreachable (crashed), recovers and claims primary."""
    data_dir = DataDirectory(str(isolated_env / "stale_dir")).ensure()

    # Create a stale lock file and dead registry entry with an unused port
    dead_lock = QLockFile(os.path.join(data_dir.root, "gui.lock"))
    assert dead_lock.tryLock(0) is True

    # Register dead instance pointing to closed port
    instance_id = instance_registry.register_instance(
        data_dir=data_dir.root,
        argv_label="crashed",
        snapshot_port=59999,
        snapshot_token="dead_token_12345",
    )

    # Unlock the QLockFile handle from this process so it can be re-locked after removing stale lock
    dead_lock.unlock()
    # Write a dummy stale lockfile directly to disk simulating crashed process
    stale_lock_path = Path(data_dir.root) / "gui.lock"
    stale_lock_path.write_text("99999999\nhost\napp\n", encoding="utf-8")

    # New launch should clean up stale lock and return primary lock
    new_lock = acquire_single_instance_lock(data_dir)
    try:
        assert isinstance(new_lock, QLockFile)
        assert new_lock.isLocked()
        # Verify stale registry entry was removed
        assert instance_registry.get_instance(instance_id) is None
    finally:
        if new_lock:
            new_lock.unlock()
