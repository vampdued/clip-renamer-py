"""Deterministic AppLifecycle, single-instance QLocalServer activation, and GUI entrypoint."""

from __future__ import annotations

import argparse
import hashlib
import sys
from collections.abc import Sequence
from typing import Literal

from PySide6.QtCore import QLockFile
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtWidgets import QApplication

from clip_renamer.adapters.tmdb_http import HttpTmdbTransport
from clip_renamer.adapters.updater_http import HttpUpdateTransport
from clip_renamer.core.facade import ClipRenamerCore
from clip_renamer.core.updater import cleanup_updates_dir
from clip_renamer.design_system import ThemeManager
from clip_renamer.storage.data_dir import resolve_data_directory
from clip_renamer.ui.main_window import MainWindow


def _pipe_name(data_dir_str: str) -> str:
    digest = hashlib.sha256(data_dir_str.encode("utf-8")).hexdigest()[:16]
    return f"clip_renamer_v2_{digest}"


def _try_activate_existing(pipe_name: str) -> bool:
    sock = QLocalSocket()
    sock.connectToServer(pipe_name)
    if not sock.waitForConnected(400):
        return False
    sock.write(b"activate\n")
    sock.flush()
    sock.waitForBytesWritten(300)
    sock.disconnectFromServer()
    return True


def main(argv: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="clip-renamer-gui")
    parser.add_argument("--data-dir", default=None, help="Override Data Directory path")
    ns, qt_args = parser.parse_known_args(list(argv) if argv is not None else sys.argv[1:])

    data_dir = resolve_data_directory(ns.data_dir).ensure_exists()
    app = QApplication([sys.argv[0], *qt_args])

    pipe = _pipe_name(str(data_dir.root))
    lock = QLockFile(str(data_dir.lock_path))
    lock.setStaleLockTime(0)
    if not lock.tryLock(100):
        _try_activate_existing(pipe)
        raise SystemExit(0)

    cleanup_updates_dir(data_dir.updates_dir)
    core = ClipRenamerCore(
        data_dir=data_dir,
        tmdb_transport=HttpTmdbTransport(),
        update_transport=HttpUpdateTransport(),
    )
    theme: Literal["dark", "light"] = "dark" if core.config.theme == "dark" else "light"
    ThemeManager().apply(app, theme)
    window = MainWindow(core)

    server = QLocalServer(window)
    QLocalServer.removeServer(pipe)
    server.listen(pipe)

    def _on_new_connection() -> None:
        conn = server.nextPendingConnection()
        if conn is not None:
            conn.close()
            conn.deleteLater()
        if window.isMaximized():
            window.showMaximized()
        else:
            window.showNormal()
        window.raise_()
        window.activateWindow()

    server.newConnection.connect(_on_new_connection)
    window.show_with_saved_state()

    try:
        rc = app.exec()
    finally:
        server.close()
        window.shutdown()
        core.close()
        lock.unlock()
    raise SystemExit(rc)


if __name__ == "__main__":
    main()
