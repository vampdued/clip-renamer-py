"""Tests for centralized UX copy formatters and UI jargon-free guardrails."""

from __future__ import annotations

import unittest
from pathlib import Path

from clip_renamer.ui.copy_format import (
    format_actor,
    format_client_names,
    format_duration,
    format_file_size,
    format_journal_kind,
    format_journal_state,
    format_lane_error,
    format_local_timestamp,
    format_plan_status,
    humanize_error,
    plural,
)

UI_ROOT = Path(__file__).resolve().parents[2] / "clip_renamer" / "ui"


class TestUxCopyFormat(unittest.TestCase):
    def test_status_kind_actor_and_client_labels(self) -> None:
        self.assertEqual(format_plan_status("will-rename"), "Ready")
        self.assertEqual(format_plan_status("duplicate-name"), "Duplicate name")
        self.assertEqual(format_plan_status("path-too-long"), "Path too long")
        self.assertEqual(format_journal_kind("clip_edit"), "Edit")
        self.assertEqual(format_journal_kind("workspace_clips"), "Workspace")
        self.assertEqual(format_journal_state("applied"), "Applied")
        self.assertEqual(format_actor("mcp"), "AI Copilot")
        self.assertEqual(format_client_names(["claude", "vscode"]), "Claude Desktop, VS Code")
        self.assertEqual(format_duration(222.4), "03:42")
        self.assertEqual(format_duration(3725), "1:02:05")
        self.assertEqual(format_duration(None), "\u2014")
        self.assertEqual(format_file_size(512), "512 B")
        self.assertEqual(format_file_size(1_572_864), "1.5 MB")
        self.assertEqual(format_file_size(2_147_483_648), "2.00 GB")
        self.assertEqual(format_file_size(None), "\u2014")

    def test_plural_timestamp_and_error_humanization(self) -> None:
        self.assertEqual(plural(1, "clip"), "1 clip")
        self.assertEqual(plural(4, "clip"), "4 clips")
        formatted = format_local_timestamp("2026-11-29T19:33:10Z")
        self.assertIn("2026", formatted)
        self.assertIn("·", formatted)
        self.assertEqual(
            humanize_error("year: year 1700 out of valid range 1888..2150"),
            "Enter a valid 4-digit release year (1888\u20132150).",
        )
        self.assertIn("TMDB lookup failed:", format_lane_error("tmdb_movie", "network timeout"))

    def test_no_forbidden_jargon_in_ui_copy(self) -> None:
        forbidden = (
            "FTS5 search",
            "Command Journal",
            "Save Actress",
            "Stage Selected in Workspace",
            "deep-module architecture",
            "Stdio MCP server initialize handshake",
            "clip(s)",
            "SQLite Data Directory",
        )
        for py in UI_ROOT.rglob("*.py"):
            if py.name == "copy_format.py":
                continue
            content = py.read_text(encoding="utf-8")
            for term in forbidden:
                self.assertNotIn(term, content, f"Forbidden jargon {term!r} found in {py.name}")


if __name__ == "__main__":
    unittest.main()
