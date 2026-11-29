"""ui.dialogs.mcp_setup_dialog — GUI dialog for one-click AI / MCP client setup and verification."""

from __future__ import annotations

import json
from typing import Any, Dict, Optional

from PySide6.QtCore import QObject, QThread, Signal, Slot
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QGridLayout,
    QLabel,
    QPlainTextEdit,
    QWidget,
)

from cli.mcp_setup import (
    find_frozen_cli_executable,
    find_uv_executable,
    run_mcp_setup,
    verify_stdio_connection,
)
from design_system import DSButton, DSDialog


class _McpVerifyWorker(QObject):
    """Run bounded-timeout MCP stdio handshake away from the GUI thread."""

    finished = Signal(dict)

    def __init__(self, data_dir: Optional[str] = None, timeout_s: float = 30.0):
        super().__init__()
        self._data_dir = data_dir
        self._timeout_s = timeout_s

    @Slot()
    def run(self) -> None:
        res = verify_stdio_connection(timeout_s=self._timeout_s, data_dir=self._data_dir)
        self.finished.emit(res)


class McpSetupDialog(DSDialog):
    """Configure Claude Desktop, Cursor, OpenCode, Antigravity, or VS Code from the GUI."""

    def __init__(
        self,
        parent: Optional[QWidget] = None,
        *,
        data_dir_path: str = "",
        instance_id: Optional[str] = None,
    ):
        super().__init__(
            title="AI / MCP Integration",
            subtitle="Connect Claude Desktop, Cursor, OpenCode, Antigravity, or VS Code to Clip Renamer.",
            icon_name="sparkles",
            parent=parent,
        )
        self._data_dir_path = data_dir_path
        self._instance_id = instance_id
        self._verify_thread: Optional[QThread] = None
        self._verify_worker: Optional[_McpVerifyWorker] = None
        self.set_preferred_size(580, 480)
        self.setMinimumSize(500, 400)

        frozen_exe = find_frozen_cli_executable()
        mode_text = f"Bundled executable ({frozen_exe})" if frozen_exe else f"Python / uv ({find_uv_executable()})"

        info_card = QFrame()
        info_card.setObjectName("DSCard")
        grid = QGridLayout(info_card)
        grid.setContentsMargins(14, 12, 14, 12)
        grid.setSpacing(8)

        def add_row(row: int, label: str, value: str) -> None:
            k = QLabel(label)
            k.setProperty("class", "field-label")
            v = QLabel(value)
            v.setWordWrap(True)
            grid.addWidget(k, row, 0)
            grid.addWidget(v, row, 1)

        add_row(0, "Server Runtime:", mode_text)
        add_row(1, "Data Directory:", data_dir_path or "Default")
        add_row(2, "Live Instance ID:", instance_id or "Not registered")
        self.content_layout.addWidget(info_card)

        snippet_label = QLabel("Standard MCP Server Snippet (Claude Desktop / Cursor):")
        snippet_label.setProperty("class", "field-label")
        self.content_layout.addWidget(snippet_label)

        preview = run_mcp_setup(print_only=True)
        self._snippet_text = json.dumps(
            {"mcpServers": {preview["server_name"]: preview["standard_definition"]}},
            indent=2,
            ensure_ascii=False,
        )

        self.snippet_box = QPlainTextEdit()
        self.snippet_box.setReadOnly(True)
        self.snippet_box.setPlainText(self._snippet_text)
        self.snippet_box.setMaximumHeight(140)
        self.content_layout.addWidget(self.snippet_box)

        self.status_label = QLabel("Ready. Click Configure Clients to auto-detect installed AI tools.")
        self.status_label.setWordWrap(True)
        self.status_label.setProperty("class", "hint-label")
        self.content_layout.addWidget(self.status_label)

        self.copy_btn = DSButton("Copy JSON", icon_name="copy", callback=self._copy_snippet)
        self.verify_btn = DSButton("Verify Server", icon_name="refresh", callback=self._verify_server)
        self.configure_btn = DSButton(
            "Configure Clients",
            variant="primary",
            icon_name="check",
            callback=self._configure_clients,
        )

        self.footer_layout.addWidget(self.copy_btn)
        self.footer_layout.addWidget(self.verify_btn)
        self.add_action_button("Close", callback=self.accept)
        self.footer_layout.addWidget(self.configure_btn)

    @Slot()
    def _copy_snippet(self) -> None:
        cb = QApplication.clipboard()
        if cb is not None:
            cb.setText(self._snippet_text)
        self.status_label.setText("Copied MCP JSON snippet to clipboard.")

    @Slot()
    def _configure_clients(self) -> None:
        try:
            res = run_mcp_setup(dry_run=False, verify=False)
            targets = res.get("targets", [])
            if not targets:
                self.status_label.setText("No supported AI client config directories were detected.")
                return
            summary = ", ".join(f"{t.get('display_name')}: {t.get('status')}" for t in targets)
            self.status_label.setText(f"Setup complete — {summary}.")
        except Exception as exc:
            self.status_label.setText(f"MCP setup failed: {exc}")

    @Slot()
    def _verify_server(self) -> None:
        if self._verify_thread is not None and self._verify_thread.isRunning():
            return
        self.verify_btn.setEnabled(False)
        self.status_label.setText("Verifying MCP stdio handshake (cold start may take up to 30s)...")
        self._verify_thread = QThread(self)
        self._verify_worker = _McpVerifyWorker(timeout_s=30.0)
        self._verify_worker.moveToThread(self._verify_thread)
        self._verify_thread.started.connect(self._verify_worker.run)
        self._verify_worker.finished.connect(self._on_verify_finished)
        self._verify_worker.finished.connect(self._verify_thread.quit)
        self._verify_thread.start()

    @Slot(dict)
    def _on_verify_finished(self, res: Dict[str, Any]) -> None:
        self.verify_btn.setEnabled(True)
        if res.get("status") == "ok":
            self.status_label.setText(
                f"Handshake succeeded in {res.get('handshake_ms', 0)} ms ({res.get('tools_count', 0)} tools exposed)."
            )
        else:
            self.status_label.setText(f"Verification failed: {res.get('error', 'unknown error')}")
