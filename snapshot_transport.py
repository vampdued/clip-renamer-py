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
- A second request type rides the same line: ``token screenshot\\n`` asks
  for a capture of the GUI's own main window instead of the state snapshot
  (see :func:`fetch_screenshot`). A bare token remains a snapshot request,
  byte-identical to the original protocol, so older clients are unaffected;
  an older server simply rejects the longer line as a bad token — a clean
  refusal, never a widened capture. The request kind is only examined
  *after* the token has matched.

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
from typing import Any, Callable, Dict, List, Optional

logger = logging.getLogger(__name__)

#: Loopback interface only — the snapshot must never be reachable off-machine.
LOOPBACK_HOST = "127.0.0.1"

#: Default client timeout (build plan §3.3: 500ms). The GUI serves a
#: pre-built in-memory dict, so a healthy listener answers in ~1ms; anything
#: slower means the GUI is gone or wedged and the caller must move on.
DEFAULT_TIMEOUT_MS = 500

#: Client timeout for screenshot requests. Unlike the snapshot, a capture
#: must hop to the GUI thread, grab the window, and PNG-encode it — on a
#: loaded machine that legitimately exceeds the snapshot's 500ms budget.
#: Still a hard bound: the call never hangs past it.
SCREENSHOT_TIMEOUT_MS = 5000

#: Largest single snapshot payload the client will accept. Snapshots are a
#: few KB (selection paths + staged edits); this bound keeps a misbehaving
#: peer from growing the client without bound.
MAX_RESPONSE_BYTES = 8 * 1024 * 1024

#: Largest request line the server will read. Tokens are 43 chars (plus an
#: optional `` screenshot`` suffix); anything longer is rejected without
#: comparison.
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


def _read_line(conn: socket.socket, limit: int, deadline: float, buffer: Optional[bytearray] = None) -> bytes:
    """Read one ``\\n``-terminated line, bounded by ``limit`` and ``deadline``.

    If ``buffer`` is provided, bytes after the newline delimiter are preserved
    in the buffer across successive reads on the same connection.
    """
    buf = buffer if buffer is not None else bytearray()
    while True:
        if b"\n" in buf:
            break
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError("timed out waiting for socket line")
        conn.settimeout(remaining)
        chunk = conn.recv(65536)
        if not chunk:
            break  # peer closed: return what we have
        buf += chunk
        if len(buf) > limit and b"\n" not in buf:
            raise SnapshotError(f"snapshot line exceeded {limit} bytes", code="not_found")

    idx = buf.find(b"\n")
    if idx >= 0:
        line = bytes(buf[:idx])
        del buf[: idx + 1]
    else:
        line = bytes(buf)
        buf.clear()

    if len(line) > limit:
        raise SnapshotError(f"snapshot line exceeded {limit} bytes", code="not_found")
    return line


class SnapshotServer:
    """The GUI side: serves ``get_snapshot()`` as JSON over loopback TCP.

    ``get_snapshot`` is called on a handler thread and must be a cheap,
    side-effect-free read — the GUI publishes ``self._latest_snapshot`` (a
    reference swap, atomic in CPython) and this server only serializes
    whatever reference it sees. It never touches the DB, the registry, or
    any widget.

    ``get_screenshot`` (optional) serves the second request type: a capture
    of the GUI's own main window, as
    ``{"format": "png", "encoding": "base64", "width": …, "height": …,
    "data": …}``. It is likewise called on a handler thread and must be
    side-effect-free; the GUI-side provider owns the hop onto the Qt main
    thread, where the actual pixmap grab has to happen. A server without a
    screenshot provider answers screenshot requests with ``not_found``.
    """

    def __init__(
        self,
        get_snapshot: Callable[[], Dict[str, Any]],
        host: str = LOOPBACK_HOST,
        get_screenshot: Optional[Callable[[], Dict[str, Any]]] = None,
        on_activate: Optional[Callable[[], Any]] = None,
        get_working_set: Optional[Callable[[Optional[List[str]]], Dict[str, Any]]] = None,
        update_working_set: Optional[Callable[[List[Dict[str, Any]], bool, float], Dict[str, Any]]] = None,
    ) -> None:
        self._get_snapshot = get_snapshot
        self._get_screenshot = get_screenshot
        self._on_activate = on_activate
        self._get_working_set = get_working_set
        self._update_working_set = update_working_set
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
        # This deadline bounds only the request-line read below. Serving
        # the request is bounded separately: the provider (the screenshot
        # hop has its own 4s timeout) and the client's overall budget.
        deadline = time.monotonic() + 5.0
        buf = bytearray()
        try:
            with conn:
                try:
                    raw_line = _read_line(conn, MAX_TOKEN_LINE_BYTES, deadline, buffer=buf)
                except SnapshotError as exc:
                    self._send(conn, {"error": {"code": exc.code, "message": exc.message}})
                    return
                # Request line: ``<token>`` (snapshot) or ``<token> <kind>``.
                # The token is compared as BYTES, before any decoding:
                # hmac.compare_digest raises TypeError on non-ASCII str
                # input, so a non-UTF-8 request line decoded first (even
                # with errors="replace") would kill this handler with no
                # reply instead of the documented bad_token envelope. The
                # kind is only examined after the token has matched, so an
                # unauthenticated peer learns nothing about request types.
                presented, _sep, kind_raw = raw_line.partition(b" ")
                if not hmac.compare_digest(presented, self._token.encode("utf-8")):
                    self._send(conn, {"error": {"code": "bad_token", "message": "Snapshot token rejected."}})
                    return
                kind = kind_raw.decode("utf-8", errors="replace").strip() or "snapshot"
                if kind == "snapshot":
                    provider = self._get_snapshot
                    failure = "Snapshot read failed."
                elif kind == "screenshot":
                    if self._get_screenshot is None:
                        self._send(
                            conn,
                            {"error": {"code": "not_found", "message": "This GUI does not serve screenshots."}},
                        )
                        return
                    provider = self._get_screenshot
                    failure = "Screenshot capture failed."
                elif kind == "activate":
                    if self._on_activate is None:
                        self._send(
                            conn,
                            {"error": {"code": "not_found", "message": "This GUI does not handle window activation."}},
                        )
                        return
                    try:
                        res = self._on_activate()
                        payload = res if isinstance(res, dict) else {"status": "activated"}
                    except Exception as exc:
                        logger.warning("Snapshot activation handler failed: %s", exc)
                        self._send(
                            conn, {"error": {"code": "operational", "message": f"Window activation failed: {exc}"}}
                        )
                        return
                    self._send(conn, payload)
                    return
                elif kind.startswith("working_set_list"):
                    if self._get_working_set is None:
                        self._send(
                            conn,
                            {"error": {"code": "not_found", "message": "This GUI does not serve working set."}},
                        )
                        return
                    paths: Optional[List[str]] = None
                    _, _sep, args_raw = kind.partition(" ")
                    if args_raw.strip():
                        try:
                            parsed_args = json.loads(args_raw.strip())
                            if isinstance(parsed_args, dict):
                                paths = parsed_args.get("paths")
                            elif isinstance(parsed_args, list):
                                paths = parsed_args
                        except Exception:
                            pass
                    try:
                        payload = self._get_working_set(paths)
                    except SnapshotError as exc:
                        self._send(conn, {"error": {"code": exc.code, "message": exc.message}})
                        return
                    except Exception as exc:
                        logger.warning("Working set list handler failed: %s", exc)
                        self._send(
                            conn, {"error": {"code": "operational", "message": f"Working set read failed: {exc}"}}
                        )
                        return
                    self._send(conn, payload)
                    return
                elif kind == "working_set_update":
                    if self._update_working_set is None:
                        self._send(
                            conn,
                            {
                                "error": {
                                    "code": "not_found",
                                    "message": "This GUI does not accept working set updates.",
                                }
                            },
                        )
                        return
                    try:
                        raw_payload = _read_line(conn, 2 * 1024 * 1024, deadline, buffer=buf)
                        payload_data = json.loads(raw_payload.decode("utf-8"))
                        if not isinstance(payload_data, dict):
                            raise ValueError("Payload must be a JSON object")
                    except Exception as exc:
                        self._send(
                            conn, {"error": {"code": "bad_request", "message": f"Malformed update payload: {exc}"}}
                        )
                        return
                    updates = payload_data.get("updates", [])
                    preserve_focused = bool(payload_data.get("preserve_focused", True))
                    try:
                        payload = self._update_working_set(updates, preserve_focused, deadline)
                    except SnapshotError as exc:
                        self._send(conn, {"error": {"code": exc.code, "message": exc.message}})
                        return
                    except Exception as exc:
                        logger.warning("Working set update handler failed: %s", exc)
                        self._send(
                            conn, {"error": {"code": "operational", "message": f"Working set update failed: {exc}"}}
                        )
                        return
                    self._send(conn, payload)
                    return
                else:
                    self._send(
                        conn,
                        {"error": {"code": "bad_request", "message": f"Unknown snapshot request: {kind!r}."}},
                    )
                    return
                try:
                    payload = provider()
                except Exception as exc:  # a read must never kill the server
                    logger.warning("Snapshot %s handler failed: %s", kind, exc)
                    self._send(conn, {"error": {"code": "operational", "message": failure}})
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


def _fetch_payload(
    host: str,
    port: int,
    request_line: str,
    timeout_ms: int,
    what: str,
) -> Dict[str, Any]:
    """One request/response exchange with a GUI listener.

    ``what`` names the request type ("snapshot" / "screenshot") for error
    messages. ``timeout_ms`` bounds the *whole* call (connect + request
    send + response read). Any failure — refused, timed out, rejected,
    undecodable — raises :class:`SnapshotError`, never a raw socket
    exception and never a hang past the timeout.
    """
    timeout_s = max(0.05, timeout_ms / 1000.0)
    deadline = time.monotonic() + timeout_s
    try:
        with socket.create_connection((host, port), timeout=timeout_s) as sock:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise SnapshotError(f"timed out connecting to the GUI {what} listener")
            sock.settimeout(remaining)
            sock.sendall(request_line.encode("utf-8") + b"\n")
            raw = _read_line(sock, MAX_RESPONSE_BYTES, deadline)
    except SnapshotError:
        raise
    except TimeoutError as exc:
        raise SnapshotError(f"timed out waiting for the GUI {what} listener: {exc}") from None
    except socket.timeout as exc:
        raise SnapshotError(f"timed out waiting for the GUI {what} listener: {exc}") from None
    except OSError as exc:
        raise SnapshotError(f"could not reach the GUI {what} listener: {exc}") from None
    try:
        payload = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError) as exc:
        raise SnapshotError(f"undecodable {what} response: {exc}") from None
    if isinstance(payload, dict) and isinstance(payload.get("error"), dict):
        err = payload["error"]
        raise SnapshotError(str(err.get("message", f"{what} rejected")), code=str(err.get("code", "not_found")))
    if not isinstance(payload, dict):
        raise SnapshotError(f"{what} response was not a JSON object")
    return payload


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
    return _fetch_payload(host, port, token, timeout_ms, "snapshot")


def fetch_screenshot(
    host: str,
    port: int,
    token: str,
    timeout_ms: int = SCREENSHOT_TIMEOUT_MS,
) -> Dict[str, Any]:
    """Fetch one capture of the GUI's own main window. Pure read, like the snapshot.

    Returns ``{"format": "png", "encoding": "base64", "width": …,
    "height": …, "data": …}``. The capture is of the application window
    only — the protocol has no way to ask for anything wider. Failures
    raise :class:`SnapshotError` exactly like :func:`fetch_snapshot`
    (a GUI build that predates screenshots rejects the request line as a
    bad token, which surfaces here as a clean error, never a hang).
    """
    payload = _fetch_payload(host, port, f"{token} screenshot", timeout_ms, "screenshot")
    if not isinstance(payload.get("data"), str) or not payload["data"]:
        raise SnapshotError("screenshot response carried no image data")
    return payload


def check_snapshot_endpoint(host: str, port: int, token: str, timeout_ms: int = DEFAULT_TIMEOUT_MS) -> Optional[str]:
    """``None`` when the endpoint answers, else the human-readable failure."""
    try:
        fetch_snapshot(host, port, token, timeout_ms=timeout_ms)
    except SnapshotError as exc:
        return exc.message
    return None


def send_activation(
    host: str,
    port: int,
    token: str,
    timeout_ms: int = DEFAULT_TIMEOUT_MS,
) -> Dict[str, Any]:
    """Send an authenticated activation signal to a running GUI window."""
    return _fetch_payload(host, port, f"{token} activate", timeout_ms, "activation")


def fetch_working_set_list(
    host: str,
    port: int,
    token: str,
    paths: Optional[List[str]] = None,
    timeout_ms: int = DEFAULT_TIMEOUT_MS,
) -> Dict[str, Any]:
    """Fetch live GUI table working set as JSON."""
    req = f"{token} working_set_list"
    if paths:
        req += f" {json.dumps({'paths': paths})}"
    return _fetch_payload(host, port, req, timeout_ms, "working_set_list")


def send_working_set_update(
    host: str,
    port: int,
    token: str,
    updates: List[Dict[str, Any]],
    preserve_focused: bool = True,
    timeout_ms: int = 2000,
) -> Dict[str, Any]:
    """Send two-line working_set_update to a live GUI listener."""
    timeout_s = max(0.05, timeout_ms / 1000.0)
    deadline = time.monotonic() + timeout_s
    header = f"{token} working_set_update\n"
    payload_body = json.dumps({"updates": updates, "preserve_focused": preserve_focused}, ensure_ascii=False) + "\n"
    wire_data = header.encode("utf-8") + payload_body.encode("utf-8")

    try:
        with socket.create_connection((host, port), timeout=timeout_s) as sock:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise SnapshotError("timed out connecting to the GUI working_set listener")
            sock.settimeout(remaining)
            sock.sendall(wire_data)
            raw = _read_line(sock, MAX_RESPONSE_BYTES, deadline)
    except SnapshotError:
        raise
    except (TimeoutError, socket.timeout) as exc:
        raise SnapshotError(f"timed out waiting for GUI working_set response: {exc}", code="timeout") from None
    except OSError as exc:
        raise SnapshotError(f"could not reach GUI working_set listener: {exc}") from None
    try:
        payload = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError) as exc:
        raise SnapshotError(f"undecodable working_set response: {exc}") from None
    if isinstance(payload, dict) and isinstance(payload.get("error"), dict):
        err = payload["error"]
        raise SnapshotError(
            str(err.get("message", "working_set update rejected")), code=str(err.get("code", "operational"))
        )
    if not isinstance(payload, dict):
        raise SnapshotError("working_set response was not a JSON object")
    return payload
