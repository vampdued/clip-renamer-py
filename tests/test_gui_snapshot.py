"""tests/test_gui_snapshot.py — Phase 3: read-only live GUI snapshot.

Covers the loopback transport (``snapshot_transport``), the GUI-side
snapshot builder/listener wiring in ``rename_app``, the control-plane op,
the MCP tool, and the CLI verb:

- listener lifecycle: bind -> registry populated -> aboutToQuit closes
- snapshot content: selection / staged edits / dialogs / probe queue /
  focused table, driven on a real offscreen window
- 100x purity: the DB and the registry are byte-identical after 100 calls
- timeout/unreachable: clean not_found-style errors, no hang, no traceback
- instance_id targeting: A vs B, default data-dir resolution, unknown ids
"""

import hashlib
import json
import os
import socket
import sqlite3
import sys
import time

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from PySide6.QtWidgets import QApplication, QDialog

import instance_registry
from clip_mcp.server import tool_gui_snapshot
from control_plane import ACTOR_MCP, ControlPlaneError, NotFoundError, build_control_plane, op_gui_snapshot
from data_directory import DATABASE_NAME, DataDirectory
from instance_registry import get_instance, instances_dir, register_instance, unregister_instance
from rename_app import ClipRenamerApp, _register_gui_instance
from rename_engine import VideoFile
from snapshot_transport import (
    DEFAULT_TIMEOUT_MS,
    SnapshotError,
    SnapshotServer,
    fetch_snapshot,
)

EMPTY_SNAPSHOT = {
    "selection": [],
    "open_dialogs": [],
    "staged_edits": {},
    "probe_queue": {"pending": 0, "active": None},
    "focused_table": None,
}


@pytest.fixture
def registry_home(tmp_path, monkeypatch):
    """Isolate the shared instance registry per test."""
    home = tmp_path / "xdg"
    home.mkdir()
    monkeypatch.setenv("XDG_DATA_HOME", str(home))
    yield home


def _db_content_hash(db_path):
    """Hash of every committed row in every table (WAL-safe)."""
    con = sqlite3.connect(db_path)
    try:
        parts = []
        tables = [row[0] for row in con.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name")]
        for table in tables:
            parts.append(table)
            for row in con.execute(f'SELECT * FROM "{table}" ORDER BY rowid'):
                parts.append(repr(row))
        return hashlib.sha256("\n".join(parts).encode("utf-8")).hexdigest()
    finally:
        con.close()


def _mock_instance(tmp_path, payload, data_dirname="idata"):
    """A fake 'GUI': listener serving ``payload`` + registry entry. Returns (iid, server)."""
    data_dir = tmp_path / data_dirname
    data_dir.mkdir(exist_ok=True)
    server = SnapshotServer(get_snapshot=lambda: dict(payload)).start()
    iid = register_instance(
        data_dir=data_dir, argv_label="mock-gui", snapshot_port=server.port, snapshot_token=server.token
    )
    return iid, server


def _two_mock_instances(tmp_path, monkeypatch, payload_a, payload_b, dir_a="dir_a", dir_b="dir_b"):
    """Two fake GUIs from this one process.

    ``register_instance`` derives the id from ``<pid>-<started_at seconds>``,
    so two same-second registrations from one process would collide and the
    second would overwrite the first's file. Distinct fake clocks keep the
    ids (and files) apart. The registry's liveness probe is stubbed because
    these are transport/targeting tests, not liveness tests: on Windows the
    fake clock would look like a recycled PID, while POSIX only checks the
    PID itself. The Windows creation-time path has its own tests in
    ``test_instance_registry.py``.
    """
    ticks = iter([1_700_000_000.0, 1_700_000_001.0])
    monkeypatch.setattr(instance_registry, "_current_process_start_epoch", lambda: next(ticks))
    monkeypatch.setattr(instance_registry, "is_pid_alive", lambda pid, started_at: True)
    first = _mock_instance(tmp_path, payload_a, dir_a)
    second = _mock_instance(tmp_path, payload_b, dir_b)
    return first, second


# ---------------------------------------------------------------------------
# Transport: SnapshotServer / fetch_snapshot (no Qt)
# ---------------------------------------------------------------------------


def test_server_serves_snapshot_and_stops():
    server = SnapshotServer(get_snapshot=lambda: {"selection": ["a.mp4"]}).start()
    try:
        assert server.running
        assert server.port > 0
        assert server.token
        payload = fetch_snapshot("127.0.0.1", server.port, server.token)
        assert payload == {"selection": ["a.mp4"]}
    finally:
        server.stop()
    assert not server.running
    with pytest.raises(SnapshotError):
        fetch_snapshot("127.0.0.1", server.port, server.token, timeout_ms=200)


def test_server_rejects_wrong_token():
    server = SnapshotServer(get_snapshot=lambda: {}).start()
    try:
        with pytest.raises(SnapshotError) as excinfo:
            fetch_snapshot("127.0.0.1", server.port, "wrong-token", timeout_ms=500)
        assert "token" in str(excinfo.value).lower()
    finally:
        server.stop()


def test_server_survives_a_failing_snapshot_reader():
    def _boom():
        raise RuntimeError("boom")

    server = SnapshotServer(get_snapshot=_boom).start()
    try:
        # The server answers with an error envelope instead of dying...
        with pytest.raises(SnapshotError):
            fetch_snapshot("127.0.0.1", server.port, server.token, timeout_ms=500)
        # ...and keeps serving afterwards.
        server._get_snapshot = lambda: {"ok": True}
        assert fetch_snapshot("127.0.0.1", server.port, server.token) == {"ok": True}
    finally:
        server.stop()


def test_fetch_dead_port_is_fast_and_clean():
    dead = socket.socket()
    dead.bind(("127.0.0.1", 0))
    dead_port = dead.getsockname()[1]
    dead.close()
    started = time.monotonic()
    with pytest.raises(SnapshotError) as excinfo:
        fetch_snapshot("127.0.0.1", dead_port, "whatever", timeout_ms=500)
    assert time.monotonic() - started < 1.0
    assert excinfo.value.code == "not_found"


def test_fetch_hanging_listener_times_out_without_hanging():
    # Listening but never accepting: the TCP handshake completes in the
    # kernel backlog, so the client must still give up on its recv timeout.
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    listener.listen(5)
    port = listener.getsockname()[1]
    try:
        started = time.monotonic()
        with pytest.raises(SnapshotError) as excinfo:
            fetch_snapshot("127.0.0.1", port, "whatever", timeout_ms=200)
        elapsed = time.monotonic() - started
        assert "timed out" in str(excinfo.value).lower()
        assert elapsed < 1.0, f"snapshot fetch hung for {elapsed:.2f}s"
        assert DEFAULT_TIMEOUT_MS == 500
    finally:
        listener.close()


# ---------------------------------------------------------------------------
# Control plane: op_gui_snapshot targeting + error shapes
# ---------------------------------------------------------------------------


def test_op_gui_snapshot_targeting_a_vs_b(tmp_path, registry_home, monkeypatch):
    (iid_a, server_a), (iid_b, server_b) = _two_mock_instances(
        tmp_path,
        monkeypatch,
        {**EMPTY_SNAPSHOT, "selection": ["a.mp4"]},
        {**EMPTY_SNAPSHOT, "selection": ["b.mp4"]},
    )
    cp = build_control_plane(data_dir=str(tmp_path / "dir_a"), actor=ACTOR_MCP)
    try:
        assert op_gui_snapshot(cp, instance_id=iid_a)["selection"] == ["a.mp4"]
        assert op_gui_snapshot(cp, instance_id=iid_b)["selection"] == ["b.mp4"]
        # Default: the live GUI registered for the caller's own data dir.
        assert op_gui_snapshot(cp)["selection"] == ["a.mp4"]
    finally:
        cp.db.close()
        server_a.stop()
        server_b.stop()
        unregister_instance(iid_a)
        unregister_instance(iid_b)


def test_op_gui_snapshot_unknown_instance_is_not_found(tmp_path, registry_home):
    cp = build_control_plane(data_dir=str(tmp_path / "caller"), actor=ACTOR_MCP)
    try:
        with pytest.raises(NotFoundError):
            op_gui_snapshot(cp, instance_id="424242-424242")
        # MCP envelope: clean JSON error, no traceback.
        result = tool_gui_snapshot(cp, instance_id="424242-424242")
        assert "Traceback" not in result
        assert json.loads(result)["error"]["code"] == "not_found"
    finally:
        cp.db.close()


def test_op_gui_snapshot_no_gui_for_data_dir_is_not_found(tmp_path, registry_home):
    cp = build_control_plane(data_dir=str(tmp_path / "lonely"), actor=ACTOR_MCP)
    try:
        with pytest.raises(NotFoundError) as excinfo:
            op_gui_snapshot(cp)
        assert "No live GUI instance" in str(excinfo.value)
    finally:
        cp.db.close()


def test_op_gui_snapshot_no_listener_is_not_found(tmp_path, registry_home):
    data_dir = tmp_path / "nolistener"
    data_dir.mkdir()
    iid = register_instance(data_dir=data_dir)  # snapshot_port/token stay None
    cp = build_control_plane(data_dir=str(tmp_path / "caller"), actor=ACTOR_MCP)
    try:
        with pytest.raises(NotFoundError) as excinfo:
            op_gui_snapshot(cp, instance_id=iid)
        assert "no snapshot listener" in str(excinfo.value).lower()
    finally:
        cp.db.close()
        unregister_instance(iid)


def test_op_gui_snapshot_ambiguous_data_dir(tmp_path, registry_home, monkeypatch):
    shared = tmp_path / "shared"
    shared.mkdir()
    (iid_a, server_a), (iid_b, server_b) = _two_mock_instances(
        tmp_path, monkeypatch, EMPTY_SNAPSHOT, EMPTY_SNAPSHOT, "shared", "shared"
    )
    cp = build_control_plane(data_dir=str(shared), actor=ACTOR_MCP)
    try:
        with pytest.raises(ControlPlaneError) as excinfo:
            op_gui_snapshot(cp)
        assert excinfo.value.code == "ambiguous"
    finally:
        cp.db.close()
        server_a.stop()
        server_b.stop()
        unregister_instance(iid_a)
        unregister_instance(iid_b)


def test_tool_gui_snapshot_unreachable_is_clean_and_fast(tmp_path, registry_home):
    dead = socket.socket()
    dead.bind(("127.0.0.1", 0))
    dead_port = dead.getsockname()[1]
    dead.close()
    data_dir = tmp_path / "dead"
    data_dir.mkdir()
    iid = register_instance(data_dir=data_dir, snapshot_port=dead_port, snapshot_token="tok")
    cp = build_control_plane(data_dir=str(tmp_path / "caller"), actor=ACTOR_MCP)
    try:
        started = time.monotonic()
        result = tool_gui_snapshot(cp, instance_id=iid)
        assert time.monotonic() - started < 1.0
        assert "Traceback" not in result
        payload = json.loads(result)
        assert payload["error"]["code"] == "not_found"
        assert "unreachable" in payload["error"]["message"].lower()
    finally:
        cp.db.close()
        unregister_instance(iid)


def test_tool_gui_snapshot_wrong_token_is_rejected(tmp_path, registry_home):
    iid, server = _mock_instance(tmp_path, EMPTY_SNAPSHOT)
    try:
        # Corrupt the token the client will present.
        entry_path = instances_dir() / f"{iid}.json"
        entry = json.loads(entry_path.read_text(encoding="utf-8"))
        entry["snapshot_token"] = "definitely-wrong"
        entry_path.write_text(json.dumps(entry), encoding="utf-8")
        cp = build_control_plane(data_dir=str(tmp_path / "caller"), actor=ACTOR_MCP)
        try:
            payload = json.loads(tool_gui_snapshot(cp, instance_id=iid))
            assert payload["error"]["code"] == "not_found"
            assert "token" in payload["error"]["message"].lower()
        finally:
            cp.db.close()
    finally:
        server.stop()
        unregister_instance(iid)


# ---------------------------------------------------------------------------
# Purity: 100 snapshots change nothing (DB content + registry bytes)
# ---------------------------------------------------------------------------


def test_snapshot_100x_leaves_db_and_registry_untouched(tmp_path, registry_home):
    from control_plane import op_codebook_add

    target_dir = tmp_path / "target"
    target_dir.mkdir()
    cp_target = build_control_plane(data_dir=str(target_dir), actor=ACTOR_MCP)
    op_codebook_add(cp_target, name="Purity Actress", code="HN999", confirmed=True)
    cp_target.db.close()
    db_path = str(DataDirectory(target_dir).file(DATABASE_NAME))

    payload = {
        "selection": ["x.mp4"],
        "open_dialogs": ["history"],
        "staged_edits": {"x.mp4": {"movie": "X"}},
        "probe_queue": {"pending": 2, "active": "y.mp4"},
        "focused_table": "clips",
    }
    iid, server = _mock_instance(tmp_path, payload, "target")
    reg_file = instances_dir() / f"{iid}.json"
    cp = build_control_plane(data_dir=str(tmp_path / "caller"), actor=ACTOR_MCP)
    try:
        before_db = _db_content_hash(db_path)
        before_registry = reg_file.read_bytes()
        first = None
        for _ in range(100):
            snap = op_gui_snapshot(cp, instance_id=iid)
            if first is None:
                first = snap
            assert snap == first == payload
        assert _db_content_hash(db_path) == before_db
        assert reg_file.read_bytes() == before_registry
    finally:
        cp.db.close()
        server.stop()
        unregister_instance(iid)


# ---------------------------------------------------------------------------
# GUI wiring (offscreen Qt): listener lifecycle through the registry
# ---------------------------------------------------------------------------


@pytest.fixture
def gui_window(tmp_path):
    window = ClipRenamerApp(data_dir=DataDirectory(tmp_path / "data"))
    yield window
    window.close()


def test_listener_lifecycle_registry_and_abouttoquit(tmp_path, registry_home, gui_window):
    app = QApplication.instance()
    window = gui_window

    window.start_snapshot_listener()
    port, token = window.snapshot_endpoint()
    assert port and token

    data_dir = DataDirectory(tmp_path / "data")
    iid = _register_gui_instance(app, data_dir, window, snapshot_port=port, snapshot_token=token)
    assert iid is not None
    entry = get_instance(iid)
    assert entry is not None
    assert entry["snapshot_port"] == port
    assert entry["snapshot_token"] == token

    # The registry entry actually reaches a live listener.
    payload = fetch_snapshot("127.0.0.1", port, token)
    assert set(payload) == {"selection", "open_dialogs", "staged_edits", "probe_queue", "focused_table"}

    # aboutToQuit closes the listener and removes the registry entry.
    app.aboutToQuit.emit()
    assert window.snapshot_endpoint() == (None, None)
    assert get_instance(iid) is None
    with pytest.raises(SnapshotError):
        fetch_snapshot("127.0.0.1", port, token, timeout_ms=200)


def test_start_snapshot_listener_is_best_effort_and_idempotent(gui_window):
    gui_window.start_snapshot_listener()
    first = gui_window.snapshot_endpoint()
    assert first[0] and first[1]
    gui_window.start_snapshot_listener()  # second call is a no-op
    assert gui_window.snapshot_endpoint() == first
    gui_window.stop_snapshot_listener()
    gui_window.stop_snapshot_listener()  # stopping twice is safe
    assert gui_window.snapshot_endpoint() == (None, None)


# ---------------------------------------------------------------------------
# GUI wiring (offscreen Qt): snapshot content follows live state
# ---------------------------------------------------------------------------


def _videos():
    v1 = VideoFile("/tmp/snap_a.mp4")
    v1.movie_name = "Alpha"
    v2 = VideoFile("/tmp/snap_b.mp4")
    v2.movie_name = "Beta"
    return v1, v2


def test_snapshot_reflects_selection(gui_window):
    v1, v2 = _videos()
    gui_window.table_controller.add_videos([v1, v2])
    assert gui_window._latest_snapshot["selection"] == []

    gui_window.table_controller.table.selectRow(0)
    QApplication.instance().processEvents()
    # The selection_changed -> _refresh_snapshot wiring updates the published
    # snapshot with no manual refresh.
    assert gui_window._latest_snapshot["selection"] == ["/tmp/snap_a.mp4"]

    gui_window.table_controller.table.clearSelection()
    QApplication.instance().processEvents()
    assert gui_window._latest_snapshot["selection"] == []


def test_snapshot_reflects_staged_edits(gui_window):
    v1, _v2 = _videos()
    gui_window.table_controller.add_videos([v1])
    # The real user flow: selecting binds the panel, typing stages edits,
    # applying clears them.
    gui_window.table_controller.table.selectRow(0)
    QApplication.instance().processEvents()
    gui_window._refresh_snapshot()
    assert gui_window._latest_snapshot["staged_edits"] == {}

    panel = gui_window.inspector_panel
    panel.movie_edit.setText("Alpha Remastered")
    panel.year_edit.setText("2024")
    gui_window._refresh_snapshot()
    assert gui_window._latest_snapshot["staged_edits"] == {
        "/tmp/snap_a.mp4": {"movie": "Alpha Remastered", "year": "2024"}
    }

    panel.editsApplied.emit()
    QApplication.instance().processEvents()
    gui_window._refresh_snapshot()
    assert gui_window._latest_snapshot["staged_edits"] == {}


def test_snapshot_reflects_open_dialogs_and_probe_queue(gui_window, monkeypatch):
    gui_window._history_dialog = QDialog()
    gui_window._actress_dialog = QDialog()

    class _StubQueue:
        def pending_count(self):
            return 3

        def active_filepaths(self):
            return ["z.mp4", "a.mp4"]

    monkeypatch.setattr(gui_window, "probe_queue", _StubQueue())
    gui_window._refresh_snapshot()
    snap = gui_window._latest_snapshot
    assert snap["open_dialogs"] == ["history", "actress_manager"]
    assert snap["probe_queue"] == {"pending": 3, "active": "a.mp4"}

    gui_window._history_dialog = None
    gui_window._actress_dialog = None
    gui_window._refresh_snapshot()
    assert gui_window._latest_snapshot["open_dialogs"] == []


def test_snapshot_reflects_focused_table(gui_window):
    gui_window.show()
    gui_window.table_controller.table.setFocus()
    QApplication.instance().processEvents()
    gui_window._refresh_snapshot()
    assert gui_window._latest_snapshot["focused_table"] == "clips"


def test_snapshot_100x_against_live_window_leaves_everything_untouched(tmp_path, registry_home, gui_window):
    window = gui_window
    v1, v2 = _videos()
    window.table_controller.add_videos([v1, v2])
    window.table_controller.table.selectRow(1)
    window.inspector_panel.bind([v2])
    window.inspector_panel.movie_edit.setText("Beta Remastered")
    window.start_snapshot_listener()
    port, token = window.snapshot_endpoint()
    window._refresh_snapshot()

    db_path = str(DataDirectory(tmp_path / "data").file(DATABASE_NAME))
    before_db = _db_content_hash(db_path)
    before_snapshot = json.loads(json.dumps(window._latest_snapshot))
    before_selection = list(window.table_controller.selected_videos())

    try:
        first = None
        for _ in range(100):
            payload = fetch_snapshot("127.0.0.1", port, token, timeout_ms=500)
            if first is None:
                first = payload
            assert payload == first
        assert first["selection"] == ["/tmp/snap_b.mp4"]
        assert first["staged_edits"] == {"/tmp/snap_b.mp4": {"movie": "Beta Remastered"}}
        # Nothing moved: DB content, published snapshot, and GUI state identical.
        assert _db_content_hash(db_path) == before_db
        assert window._latest_snapshot == before_snapshot
        assert window.table_controller.selected_videos() == before_selection
    finally:
        window.stop_snapshot_listener()


# ---------------------------------------------------------------------------
# CLI: gui-snapshot verb
# ---------------------------------------------------------------------------


def test_cli_gui_snapshot(tmp_path, registry_home, capsys):
    from cli.__main__ import main as cli_main

    iid, server = _mock_instance(tmp_path, {**EMPTY_SNAPSHOT, "selection": ["cli.mp4"]})
    try:
        rc = cli_main(["--data-dir", str(tmp_path / "cli"), "gui-snapshot", "--instance-id", iid])
        assert rc == 0
        out = json.loads(capsys.readouterr().out)
        assert out["selection"] == ["cli.mp4"]

        rc = cli_main(["--data-dir", str(tmp_path / "cli"), "gui-snapshot", "--instance-id", "424242-424242"])
        assert rc == 2
        captured = capsys.readouterr()
        err = json.loads(captured.err)
        assert err["error"]["code"] == "not_found"
        assert "Traceback" not in captured.err
    finally:
        server.stop()
        unregister_instance(iid)


def test_cli_gui_snapshot_creates_zero_files_in_target_data_dir(tmp_path, registry_home, capsys):
    """Regression: ``cli gui-snapshot --instance-id`` must not touch the target data dir.

    The CLI skips the ``targeted_plane`` wrapper for ``gui-snapshot``: the op
    resolves the instance through the registry itself and performs zero
    data-dir access. Wrapping it would open (and first-run-seed) the target
    GUI's live SQLite file — lock contention plus a write on a read-only path.
    """
    from cli.__main__ import main as cli_main

    iid, server = _mock_instance(tmp_path, {**EMPTY_SNAPSHOT, "selection": ["cli.mp4"]})
    target_dir = tmp_path / "idata"  # fresh dir: created by _mock_instance, nothing in it
    try:
        assert [p.name for p in sorted(target_dir.iterdir())] == []
        rc = cli_main(["--data-dir", str(tmp_path / "cli"), "gui-snapshot", "--instance-id", iid])
        assert rc == 0
        out = json.loads(capsys.readouterr().out)
        assert out["selection"] == ["cli.mp4"]
        # No DB, no plans dir, no tmdb cache: the snapshot is pure loopback TCP.
        assert [p.name for p in sorted(target_dir.iterdir())] == []
    finally:
        server.stop()
        unregister_instance(iid)
