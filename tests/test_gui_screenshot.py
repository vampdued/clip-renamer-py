"""tests/test_gui_screenshot.py — Issue #2 Tier 2: gui.screenshot visual inspect.

Covers the screenshot request type on the Phase 3 loopback transport, the
control-plane op, the MCP tool, the CLI verb, and the GUI-side capture:

- the app window ONLY is ever captured (structurally: ``QWidget.grab()`` on
  the main window — no screen/desktop API exists in the path), so a second
  top-level window never leaks into the capture
- the capture is a decodable PNG of the main window at its real size
- token required; unknown request kinds rejected; a GUI without a
  screenshot provider (or predating the request type) fails cleanly
- no-GUI / stale instance surfaces as the same not_found envelope discipline
  as gui.snapshot, and a capture writes nothing (DB + registry purity)
"""

import base64
import hashlib
import json
import os
import socket
import sqlite3
import sys
import threading
import time

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication, QDialog, QWidget

from clip_mcp.server import tool_gui_screenshot
from control_plane import ACTOR_MCP, NotFoundError, build_control_plane, op_gui_screenshot
from data_directory import DATABASE_NAME, DataDirectory
from instance_registry import register_instance, unregister_instance
from rename_app import ClipRenamerApp
from snapshot_transport import SnapshotError, SnapshotServer, fetch_screenshot, fetch_snapshot

FAKE_CAPTURE = {
    "format": "png",
    "encoding": "base64",
    "width": 4,
    "height": 3,
    "data": base64.b64encode(b"not-a-real-png").decode("ascii"),
}


@pytest.fixture
def registry_home(tmp_path, monkeypatch):
    """Isolate the shared instance registry per test (mirrors test_gui_snapshot)."""
    home = tmp_path / "xdg"
    home.mkdir()
    monkeypatch.setenv("XDG_DATA_HOME", str(home))
    yield home


def _raw_request(port, line):
    """Send one raw request line, return the parsed JSON reply."""
    return _raw_request_bytes(port, line.encode("utf-8"))


def _raw_request_bytes(port, data):
    """Send raw bytes as the request line, return the parsed JSON reply."""
    with socket.create_connection(("127.0.0.1", port), timeout=2.0) as sock:
        sock.sendall(data + b"\n")
        buf = bytearray()
        while b"\n" not in buf:
            chunk = sock.recv(65536)
            if not chunk:
                break
            buf += chunk
    return json.loads(bytes(buf).partition(b"\n")[0].decode("utf-8"))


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


# ---------------------------------------------------------------------------
# Transport: screenshot request type on the snapshot listener (no Qt needed)
# ---------------------------------------------------------------------------


def test_server_serves_screenshot_and_snapshot_on_one_listener():
    server = SnapshotServer(
        get_snapshot=lambda: {"selection": ["a.mp4"]},
        get_screenshot=lambda: dict(FAKE_CAPTURE),
    ).start()
    try:
        assert fetch_screenshot("127.0.0.1", server.port, server.token) == FAKE_CAPTURE
        # The original protocol is untouched: a bare token is still a snapshot.
        assert fetch_snapshot("127.0.0.1", server.port, server.token) == {"selection": ["a.mp4"]}
    finally:
        server.stop()


def test_screenshot_request_requires_the_token():
    server = SnapshotServer(get_snapshot=lambda: {}, get_screenshot=lambda: dict(FAKE_CAPTURE)).start()
    try:
        with pytest.raises(SnapshotError) as excinfo:
            fetch_screenshot("127.0.0.1", server.port, "wrong-token", timeout_ms=500)
        assert excinfo.value.code == "bad_token"
        assert "token" in str(excinfo.value).lower()
    finally:
        server.stop()


def test_screenshot_request_without_provider_is_not_found():
    """A listener wired without a capture provider refuses cleanly."""
    server = SnapshotServer(get_snapshot=lambda: {"selection": []}).start()
    try:
        with pytest.raises(SnapshotError) as excinfo:
            fetch_screenshot("127.0.0.1", server.port, server.token, timeout_ms=500)
        assert excinfo.value.code == "not_found"
        assert "screenshot" in str(excinfo.value).lower()
    finally:
        server.stop()


def test_unknown_request_kind_is_rejected_after_token_check():
    server = SnapshotServer(get_snapshot=lambda: {"ok": True}, get_screenshot=lambda: dict(FAKE_CAPTURE)).start()
    try:
        # Bad token + bogus kind: the token check fires first — the kind is
        # never examined for an unauthenticated peer.
        reply = _raw_request(server.port, "wrong-token bogus")
        assert reply["error"]["code"] == "bad_token"
        # Valid token + bogus kind: clean bad_request, and the server
        # keeps serving both real request types afterwards.
        reply = _raw_request(server.port, f"{server.token} bogus")
        assert reply["error"]["code"] == "bad_request"
        assert fetch_snapshot("127.0.0.1", server.port, server.token) == {"ok": True}
        assert fetch_screenshot("127.0.0.1", server.port, server.token) == FAKE_CAPTURE
    finally:
        server.stop()


def test_non_utf8_request_line_gets_bad_token_not_a_dead_handler():
    """A request line that is not valid UTF-8 must still receive the
    documented bad_token reply. Regression pin: the handler used to decode
    first (errors="replace") and hmac.compare_digest then raised TypeError
    on the non-ASCII replacement characters — the handler thread died with
    no reply at all, and the client saw a dropped connection instead of an
    error envelope."""
    server = SnapshotServer(get_snapshot=lambda: {"ok": True}, get_screenshot=lambda: dict(FAKE_CAPTURE)).start()
    try:
        assert _raw_request_bytes(server.port, b"\xff\xfe\x80garbage")["error"]["code"] == "bad_token"
        assert _raw_request_bytes(server.port, b"\xff\xfe screenshot")["error"]["code"] == "bad_token"
        # The handler survived: both real request types still serve.
        assert fetch_snapshot("127.0.0.1", server.port, server.token) == {"ok": True}
        assert fetch_screenshot("127.0.0.1", server.port, server.token) == FAKE_CAPTURE
    finally:
        server.stop()


def test_screenshot_provider_failure_surfaces_and_server_survives():
    def _boom():
        raise RuntimeError("grab exploded")

    server = SnapshotServer(get_snapshot=lambda: {"ok": True}, get_screenshot=_boom).start()
    try:
        with pytest.raises(SnapshotError) as excinfo:
            fetch_screenshot("127.0.0.1", server.port, server.token, timeout_ms=500)
        assert excinfo.value.code == "operational"
        assert fetch_snapshot("127.0.0.1", server.port, server.token) == {"ok": True}
    finally:
        server.stop()


def test_fetch_screenshot_rejects_a_payload_without_image_data():
    server = SnapshotServer(get_snapshot=lambda: {}, get_screenshot=lambda: {"format": "png"}).start()
    try:
        with pytest.raises(SnapshotError) as excinfo:
            fetch_screenshot("127.0.0.1", server.port, server.token, timeout_ms=500)
        assert "no image data" in str(excinfo.value).lower()
    finally:
        server.stop()


# ---------------------------------------------------------------------------
# Control plane + MCP + CLI: op_gui_screenshot targeting + error shapes
# ---------------------------------------------------------------------------


def _mock_gui(tmp_path, data_dirname="idata"):
    """A fake 'GUI': listener with a screenshot provider + registry entry."""
    data_dir = tmp_path / data_dirname
    data_dir.mkdir(exist_ok=True)
    server = SnapshotServer(
        get_snapshot=lambda: {"selection": []},
        get_screenshot=lambda: dict(FAKE_CAPTURE),
    ).start()
    iid = register_instance(
        data_dir=data_dir, argv_label="mock-gui", snapshot_port=server.port, snapshot_token=server.token
    )
    return iid, server


def test_op_gui_screenshot_returns_the_capture(tmp_path, registry_home):
    iid, server = _mock_gui(tmp_path)
    cp = build_control_plane(data_dir=str(tmp_path / "caller"), actor=ACTOR_MCP)
    try:
        assert op_gui_screenshot(cp, instance_id=iid) == FAKE_CAPTURE
        # Default resolution: the live GUI registered for the caller's own dir.
        cp_own = build_control_plane(data_dir=str(tmp_path / "idata"), actor=ACTOR_MCP)
        try:
            assert op_gui_screenshot(cp_own) == FAKE_CAPTURE
        finally:
            cp_own.db.close()
    finally:
        cp.db.close()
        server.stop()
        unregister_instance(iid)


def test_op_gui_screenshot_unknown_instance_is_not_found(tmp_path, registry_home):
    cp = build_control_plane(data_dir=str(tmp_path / "caller"), actor=ACTOR_MCP)
    try:
        with pytest.raises(NotFoundError):
            op_gui_screenshot(cp, instance_id="424242-424242")
        # MCP envelope: clean JSON error, no traceback.
        result = tool_gui_screenshot(cp, instance_id="424242-424242")
        assert "Traceback" not in result
        assert json.loads(result)["error"]["code"] == "not_found"
    finally:
        cp.db.close()


def test_op_gui_screenshot_no_gui_for_data_dir_is_not_found(tmp_path, registry_home):
    cp = build_control_plane(data_dir=str(tmp_path / "lonely"), actor=ACTOR_MCP)
    try:
        with pytest.raises(NotFoundError) as excinfo:
            op_gui_screenshot(cp)
        assert "No live GUI instance" in str(excinfo.value)
    finally:
        cp.db.close()


def test_op_gui_screenshot_no_listener_is_not_found(tmp_path, registry_home):
    data_dir = tmp_path / "nolistener"
    data_dir.mkdir()
    iid = register_instance(data_dir=data_dir)  # snapshot_port/token stay None
    cp = build_control_plane(data_dir=str(tmp_path / "caller"), actor=ACTOR_MCP)
    try:
        with pytest.raises(NotFoundError) as excinfo:
            op_gui_screenshot(cp, instance_id=iid)
        assert "no snapshot listener" in str(excinfo.value).lower()
    finally:
        cp.db.close()
        unregister_instance(iid)


def test_op_gui_screenshot_provider_failure_is_not_found(tmp_path, registry_home):
    """A capture that fails on the GUI side surfaces through the op with
    the same not_found discipline as an unreachable GUI — the transport's
    operational code is deliberately collapsed at this layer, exactly as
    gui.snapshot collapses its fetch failures."""

    def _boom():
        raise RuntimeError("grab exploded")

    data_dir = tmp_path / "idata"
    data_dir.mkdir()
    server = SnapshotServer(get_snapshot=lambda: {}, get_screenshot=_boom).start()
    iid = register_instance(
        data_dir=data_dir, argv_label="mock-gui", snapshot_port=server.port, snapshot_token=server.token
    )
    cp = build_control_plane(data_dir=str(tmp_path / "caller"), actor=ACTOR_MCP)
    try:
        with pytest.raises(NotFoundError):
            op_gui_screenshot(cp, instance_id=iid)
    finally:
        cp.db.close()
        server.stop()
        unregister_instance(iid)


def test_tool_gui_screenshot_stamps_the_effective_target(tmp_path, registry_home):
    iid, server = _mock_gui(tmp_path)
    cp = build_control_plane(data_dir=str(tmp_path / "caller"), actor=ACTOR_MCP)
    try:
        payload = json.loads(tool_gui_screenshot(cp, instance_id=iid))
        assert payload["data"] == FAKE_CAPTURE["data"]
        # Both halves of the Tier 1+2 target echo ride the screenshot too.
        assert payload["data_dir"] == str(tmp_path / "idata")
        assert payload["instance_id"] == iid
    finally:
        cp.db.close()
        server.stop()
        unregister_instance(iid)


def test_cli_gui_screenshot(tmp_path, registry_home, capsys):
    from cli.__main__ import main as cli_main

    iid, server = _mock_gui(tmp_path)
    try:
        rc = cli_main(["--data-dir", str(tmp_path / "cli"), "gui-screenshot", "--instance-id", iid])
        assert rc == 0
        out = json.loads(capsys.readouterr().out)
        assert out["data"] == FAKE_CAPTURE["data"]

        rc = cli_main(["--data-dir", str(tmp_path / "cli"), "gui-screenshot", "--instance-id", "424242-424242"])
        assert rc == 2
        captured = capsys.readouterr()
        err = json.loads(captured.err)
        assert err["error"]["code"] == "not_found"
        assert "Traceback" not in captured.err
    finally:
        server.stop()
        unregister_instance(iid)


def test_cli_gui_screenshot_creates_zero_files_in_target_data_dir(tmp_path, registry_home, capsys):
    """Mirror of the gui-snapshot regression: the op does zero data-dir access."""
    from cli.__main__ import main as cli_main

    iid, server = _mock_gui(tmp_path)
    target_dir = tmp_path / "idata"
    try:
        assert [p.name for p in sorted(target_dir.iterdir())] == []
        rc = cli_main(["--data-dir", str(tmp_path / "cli"), "gui-screenshot", "--instance-id", iid])
        assert rc == 0
        assert json.loads(capsys.readouterr().out)["data"] == FAKE_CAPTURE["data"]
        assert [p.name for p in sorted(target_dir.iterdir())] == []
    finally:
        server.stop()
        unregister_instance(iid)


# ---------------------------------------------------------------------------
# GUI wiring (offscreen Qt): the capture is the app window, only the window
# ---------------------------------------------------------------------------


@pytest.fixture
def gui_window(tmp_path):
    window = ClipRenamerApp(data_dir=DataDirectory(tmp_path / "data"))
    yield window
    window.close()


def _fetch_capture_with_event_pump(port, token):
    """fetch_screenshot from a worker thread while THIS thread pumps Qt events.

    In production the MCP client is another process and the GUI's event
    loop is free; in one test process the fetch must not block the GUI
    thread, or the queued grab slot could never run — the exact threading
    model the bridge exists for.
    """
    result = {}

    def _go():
        try:
            result["payload"] = fetch_screenshot("127.0.0.1", port, token)
        except Exception as exc:  # surfaced to the asserting thread below
            result["error"] = exc

    worker = threading.Thread(target=_go, daemon=True)
    worker.start()
    app = QApplication.instance()
    deadline = time.monotonic() + 15.0
    while worker.is_alive() and time.monotonic() < deadline:
        app.processEvents()
        worker.join(timeout=0.02)
    assert not worker.is_alive(), "screenshot fetch hung"
    if "error" in result:
        raise result["error"]
    return result["payload"]


def _decode(payload):
    image = QImage()
    assert image.loadFromData(base64.b64decode(payload["data"]), "PNG")
    return image


def _capture_size(window):
    """Expected capture dimensions: QWidget.grab() renders in DEVICE pixels,
    so the image is the window's logical size times its device pixel ratio
    (1.5 on this offscreen platform; 1.25 on a 125%-scaled Windows desktop).
    The payload's width/height describe the image, and must match it."""
    dpr = window.devicePixelRatioF()
    return (round(window.width() * dpr), round(window.height() * dpr))


def test_window_capture_is_a_decodable_png_of_the_window(gui_window):
    window = gui_window
    window.resize(640, 480)
    window.show()
    QApplication.instance().processEvents()

    payload = window._capture_window_payload()
    assert payload["format"] == "png"
    assert payload["encoding"] == "base64"
    assert (payload["width"], payload["height"]) == _capture_size(window)

    image = _decode(payload)
    assert (image.width(), image.height()) == _capture_size(window)
    # A real render, not a blank frame: the styled window has many colors.
    colors = {
        image.pixelColor(x, y).rgb()
        for x in range(0, image.width(), 16)
        for y in range(0, image.height(), 16)
    }
    assert len(colors) > 4


def test_window_capture_through_the_listener(gui_window):
    window = gui_window
    window.resize(560, 420)
    window.show()
    window.start_snapshot_listener()
    try:
        port, token = window.snapshot_endpoint()
        payload = _fetch_capture_with_event_pump(port, token)
        image = _decode(payload)
        assert (image.width(), image.height()) == _capture_size(window)
        # The same listener still serves plain snapshots.
        assert fetch_snapshot("127.0.0.1", port, token)["selection"] == []
    finally:
        window.stop_snapshot_listener()


def test_capture_never_includes_other_windows(gui_window):
    window = gui_window
    window.resize(520, 400)
    window.show()
    other = QWidget()
    other.resize(300, 200)
    other.setStyleSheet("background-color: #ff0000;")
    other.show()
    QApplication.instance().processEvents()
    try:
        payload = window._capture_window_payload()
        image = _decode(payload)
        # The capture is the app window's size — not the other window's,
        # not any union of the two.
        assert (image.width(), image.height()) == _capture_size(window)
        red = (255, 0, 0)
        sampled = {
            (lambda c: (c.red(), c.green(), c.blue()))(image.pixelColor(x, y))
            for x in range(0, image.width(), 8)
            for y in range(0, image.height(), 8)
        }
        assert red not in sampled
    finally:
        other.close()


def test_capture_works_while_a_modal_dialog_is_open(gui_window):
    """The strong form of the modal claim: the dialog runs exec() — a
    nested event loop on the GUI thread — while the capture arrives over
    the listener from another thread. The nested loop must still deliver
    the queued grab slot, and the capture is the main window: the modal is
    a separate top-level, never composited in."""
    from PySide6.QtCore import QMetaObject, Qt, QTimer

    window = gui_window
    window.resize(520, 400)
    window.show()
    window.start_snapshot_listener()
    dialog = QDialog(window)
    dialog.setWindowTitle("Modal in the way")
    dialog.resize(222, 111)
    dialog.setModal(True)
    result = {}

    def _fetch():
        try:
            port, token = window.snapshot_endpoint()
            result["payload"] = fetch_screenshot("127.0.0.1", port, token)
        except Exception as exc:  # surfaced to the asserting thread below
            result["error"] = exc
        finally:
            # Thread-safe close, queued onto the GUI thread: ends exec()
            # as soon as the fetch settles, pass or fail.
            QMetaObject.invokeMethod(dialog, "reject", Qt.ConnectionType.QueuedConnection)

    worker = threading.Thread(target=_fetch, daemon=True)
    try:
        worker.start()
        # Safety net: exec() can never wedge the test suite.
        QTimer.singleShot(5000, dialog.reject)
        dialog.exec()
        worker.join(timeout=10)
        assert not worker.is_alive(), "screenshot fetch hung behind the modal"
        if "error" in result:
            raise result["error"]
        image = _decode(result["payload"])
        assert (image.width(), image.height()) == _capture_size(window)
    finally:
        dialog.close()
        window.stop_snapshot_listener()


def test_capture_failure_is_a_clean_error_not_a_widened_capture(gui_window, monkeypatch):
    def _no_grab():
        raise RuntimeError("render unavailable")

    monkeypatch.setattr(gui_window, "_grab_window_png", _no_grab)
    with pytest.raises(RuntimeError, match="render unavailable"):
        gui_window._capture_window_payload()


def test_capture_downscales_oversized_windows(gui_window, monkeypatch):
    """The side cap is the only guard keeping the payload under the
    transport's response bound. Shrink it so the branch runs at
    test-window sizes: the capture is scaled proportionally BEFORE
    encoding, and the payload reports the scaled size."""
    monkeypatch.setattr("rename_app._SCREENSHOT_MAX_SIDE", 120)
    window = gui_window
    window.resize(640, 480)
    window.show()
    QApplication.instance().processEvents()
    payload = window._capture_window_payload()
    image = _decode(payload)
    assert max(image.width(), image.height()) == 120
    assert (payload["width"], payload["height"]) == (image.width(), image.height())
    # Aspect preserved (4:3 in, 4:3 out).
    assert image.width() * 3 == image.height() * 4


def test_capture_over_the_payload_cap_retries_at_half_size(gui_window, monkeypatch):
    window = gui_window
    window.resize(640, 480)
    window.show()
    QApplication.instance().processEvents()
    full = window._capture_window_payload()
    # A cap just under the full-size payload forces the one halving
    # retry; the half-size encode fits comfortably under it.
    monkeypatch.setattr("rename_app._SCREENSHOT_MAX_BASE64", len(full["data"]) - 1)
    payload = window._capture_window_payload()
    assert (payload["width"], payload["height"]) == (full["width"] // 2, full["height"] // 2)
    assert len(payload["data"]) <= len(full["data"]) - 1


def test_capture_still_over_the_cap_after_the_retry_fails_cleanly(gui_window, monkeypatch):
    monkeypatch.setattr("rename_app._SCREENSHOT_MAX_BASE64", 64)
    window = gui_window
    window.resize(640, 480)
    window.show()
    QApplication.instance().processEvents()
    with pytest.raises(RuntimeError, match="size bound"):
        window._capture_window_payload()


def test_hop_timeout_raises_and_the_late_slot_skips_the_grab(gui_window, monkeypatch):
    """A GUI thread that never answers: the provider raises at the hop
    timeout instead of hanging, and when the queued request is finally
    delivered the slot sees the abandoned flag and skips the grab — no
    GUI-thread time is burned on a capture nobody is waiting for."""
    monkeypatch.setattr("rename_app._SCREENSHOT_HOP_TIMEOUT_S", 0.3)
    grabs = []
    monkeypatch.setattr(gui_window, "_grab_window_png", lambda: grabs.append(1) or dict(FAKE_CAPTURE))
    window = gui_window
    window.show()
    outcome = {}

    def _call_provider():
        try:
            window._capture_window_payload()
        except RuntimeError as exc:
            outcome["error"] = str(exc)

    worker = threading.Thread(target=_call_provider, daemon=True)
    worker.start()
    # Deliberately no event pumping: this thread IS the GUI thread, and
    # it stays "wedged" until the provider's hop timeout fires.
    worker.join(timeout=10)
    assert not worker.is_alive(), "screenshot provider hung past its hop timeout"
    assert "did not answer" in outcome["error"]
    # Un-wedge: the queued slot is delivered, sees the flag, skips the grab.
    QApplication.instance().processEvents()
    assert grabs == []


def test_screenshots_leave_db_and_snapshot_untouched(gui_window, tmp_path):
    window = gui_window
    window.resize(480, 360)
    window.show()
    window.start_snapshot_listener()
    try:
        port, token = window.snapshot_endpoint()
        db_path = str(DataDirectory(tmp_path / "data").file(DATABASE_NAME))
        before_db = _db_content_hash(db_path)
        before_snapshot = json.loads(json.dumps(window._latest_snapshot))
        for _ in range(5):
            payload = _fetch_capture_with_event_pump(port, token)
            assert payload["format"] == "png"
        assert _db_content_hash(db_path) == before_db
        assert window._latest_snapshot == before_snapshot
    finally:
        window.stop_snapshot_listener()
