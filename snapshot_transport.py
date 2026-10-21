"""snapshot_transport.py — Loopback TCP transport for the read-only GUI snapshot.

Phase 3 of the MCP live-GUI build (build plan §3.3). The GUI binds
``127.0.0.1:0`` (ephemeral port) on a daemon thread and serves its latest
in-memory snapshot as JSON; the control plane / CLI / MCP fetch it with a
short timeout. Loopback TCP was locked over a sidecar file because a sidecar
rewritten on every selection change would hit ``PermissionError``
(WinError 5/32) on Windows if the MCP had it open for reading at that
millisecond, and would add disk I/O on the UI thread.

Protocol (deliberately tiny):

- Client connects to ``127.0.0.1:<port>``, sends the registry token as one
  UTF-8 line (``token\\n``), then reads one JSON line back.
- The token is the per-launch ``secrets.token_urlsafe(32)`` value recorded in
  the instance registry file — the same trust boundary as the data dir
  itself (local, single-user machine). It is compared with
  ``hmac.compare_digest``.
- A wrong token gets ``{"error": {"code": "bad_token", ...}}`` and the
  connection is closed. The server never drives the UI: the handler only
  reads the published snapshot reference and serializes it.

Stdlib only (socket, threading, secrets, hmac, json) and **no Qt** — this
module must import cleanly in the headless MCP/CLI processes.
"""

from __future__ import annotations

import hmac
import json
import logging
import secrets
import socket
import threading
import time
from typing import Any, Callable, Dict, Optional

logger = logging.getLogger(__name__)

#: Loopback interface only — the snapshot must never be reachable off-machine.
LOOPBACK_HOST = "127.0.0.1"

#: Default client timeout (build plan §3.3: 500ms). The GUI serves a
#: pre-built in-memory dict, so a healthy listener answers in ~1ms; anything
#: slower means the GUI is gone or wedged and the caller must move on.
DEFAULT_TIMEOUT_MS = 500

#: Largest single snapshot payload the client will accept. Snapshots are a
#: few KB (selection paths + staged edits); this bound keeps a misbehaving
#: peer from growing the client without bound.
MAX_RESPONSE_BYTES = 8 * 1024 * 1024

#: Largest token line the server will read. Tokens are 43 chars; anything
#: longer is rejected without comparison.
MAX_TOKEN_LINE_BYTES = 256


class SnapshotError(Exception):
    """The snapshot could not be fetched: unreachable, timed out, or rejected.

    Carries a machine-readable ``code`` so the control plane can surface a
    clean ``not_found``-style error (no traceback) to MCP/CLI consumers.
    """

    def __init__(self, message: str, code: str = "not_found") -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def _read_line(conn: socket.socket, limit: int, deadline: float) -> bytes:
    """Read one ``\\n``-terminated line, bounded by ``limit`` and ``deadline``."""
    buf = bytearray()
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError("timed out waiting for snapshot response")
        conn.settimeout(remaining)
        chunk = conn.recv(65536)
        if not chunk:
            break  # peer closed: return what we have
        buf += chunk
        if b"\n" in buf:
            break
        if len(buf) > limit:
            raise SnapshotError(f"snapshot line exceeded {limit} bytes", code="not_found")
    line, _, _ = bytes(buf).partition(b"\n")
    return line


class SnapshotServer:
    """The GUI side: serves ``get_snapshot()`` as JSON over loopback TCP.

    ``get_snapshot`` is called on a handler thread and must be a cheap,
    side-effect-free read — the GUI publishes ``self._latest_snapshot`` (a
    reference swap, atomic in CPython) and this server only serializes
    whatever reference it sees. It never touches the DB, the registry, or
    any widget.
    """

    def __init__(
        self,
        get_snapshot: Callable[[], Dict[str, Any]],
        host: str = LOOPBACK_HOST,
    ) -> None:
        self._get_snapshot = get_snapshot
        self._token = secrets.token_urlsafe(32)
        self._stop = threading.Event()
        self._sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        # Binding here (not in start()) surfaces "cannot bind" at GUI startup,
        # while the GUI is still in a position to log it and continue.
        self._sock.bind((host, 0))
        self._sock.listen(8)
        self._port = int(self._sock.getsockname()[1])
        self._thread = threading.Thread(target=self._serve, name="snapshot-listener", daemon=True)

    @property
    def port(self) -> int:
        return self._port

    @property
    def token(self) -> str:
        return self._token

    @property
    def running(self) -> bool:
        return self._thread.is_alive()

    def start(self) -> "SnapshotServer":
        """Begin accepting on the daemon thread. Idempotent."""
        if not self._thread.is_alive() and not self._stop.is_set():
            self._thread.start()
        return self

    def stop(self, timeout: float = 2.0) -> None:
        """Stop accepting and wait (briefly) for the thread to exit.

        Called from ``QApplication.aboutToQuit``: closing the listening
        socket unblocks ``accept()`` immediately, the thread is a daemon
        (it can never wedge GUI shutdown), and the join is time-bounded.
        """
        self._stop.set()
        try:
            self._sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        try:
            self._sock.close()
        except OSError:
            pass
        if self._thread.is_alive():
            self._thread.join(timeout=timeout)

    # -- accept loop ------------------------------------------------------

    def _serve(self) -> None:
        self._sock.settimeout(0.5)
        while not self._stop.is_set():
            try:
                conn, _peer = self._sock.accept()
            except socket.timeout:
                continue
            except OSError:
                break  # socket closed by stop()
            # One daemon thread per connection: a slow reader must never
            # stall the accept loop for the next snapshot request.
            worker = threading.Thread(target=self._handle, args=(conn,), name="snapshot-conn", daemon=True)
            worker.start()

    def _handle(self, conn: socket.socket) -> None:
        deadline = time.monotonic() + 5.0
        try:
            with conn:
                try:
                    raw_token = _read_line(conn, MAX_TOKEN_LINE_BYTES, deadline)
                except SnapshotError as exc:
                    self._send(conn, {"error": {"code": exc.code, "message": exc.message}})
                    return
                presented = raw_token.decode("utf-8", errors="replace")
                if not hmac.compare_digest(presented, self._token):
                    self._send(conn, {"error": {"code": "bad_token", "message": "Snapshot token rejected."}})
                    return
                try:
                    payload = self._get_snapshot()
                except Exception as exc:  # a snapshot read must never kill the server
                    logger.warning("Snapshot handler failed to read state: %s", exc)
                    self._send(
                        conn,
                        {"error": {"code": "operational", "message": "Snapshot read failed."}},
                    )
                    return
                self._send(conn, payload)
        except (OSError, TimeoutError) as exc:
            logger.debug("Snapshot connection dropped: %s", exc)

    @staticmethod
    def _send(conn: socket.socket, payload: Dict[str, Any]) -> None:
        try:
            data = (json.dumps(payload, ensure_ascii=False) + "\n").encode("utf-8")
        except (TypeError, ValueError) as exc:
            data = (
                json.dumps({"error": {"code": "operational", "message": f"Unserializable snapshot: {exc}"}}) + "\n"
            ).encode("utf-8")
        try:
            conn.sendall(data)
        except OSError:
            pass


def fetch_snapshot(
    host: str,
    port: int,
    token: str,
    timeout_ms: int = DEFAULT_TIMEOUT_MS,
) -> Dict[str, Any]:
    """Fetch one snapshot from a GUI listener. Pure read; never writes anything.

    Connects to ``host:port`` with ``timeout_ms`` bounding the *whole* call
    (connect + token send + response read). Any failure — refused, timed
    out, bad token, undecodable — raises :class:`SnapshotError`, never a raw
    socket exception and never a hang past the timeout.
    """
    timeout_s = max(0.05, timeout_ms / 1000.0)
    deadline = time.monotonic() + timeout_s
    try:
        with socket.create_connection((host, port), timeout=timeout_s) as sock:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise SnapshotError("timed out connecting to the GUI snapshot listener")
            sock.settimeout(remaining)
            sock.sendall(token.encode("utf-8") + b"\n")
            raw = _read_line(sock, MAX_RESPONSE_BYTES, deadline)
    except SnapshotError:
        raise
    except TimeoutError as exc:
        raise SnapshotError(f"timed out waiting for the GUI snapshot listener: {exc}") from None
    except socket.timeout as exc:
        raise SnapshotError(f"timed out waiting for the GUI snapshot listener: {exc}") from None
    except OSError as exc:
        raise SnapshotError(f"could not reach the GUI snapshot listener: {exc}") from None
    try:
        payload = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError) as exc:
        raise SnapshotError(f"undecodable snapshot response: {exc}") from None
    if isinstance(payload, dict) and isinstance(payload.get("error"), dict):
        err = payload["error"]
        raise SnapshotError(str(err.get("message", "snapshot rejected")), code=str(err.get("code", "not_found")))
    if not isinstance(payload, dict):
        raise SnapshotError("snapshot response was not a JSON object")
    return payload


def check_snapshot_endpoint(host: str, port: int, token: str, timeout_ms: int = DEFAULT_TIMEOUT_MS) -> Optional[str]:
    """``None`` when the endpoint answers, else the human-readable failure."""
    try:
        fetch_snapshot(host, port, token, timeout_ms=timeout_ms)
    except SnapshotError as exc:
        return exc.message
    return None
