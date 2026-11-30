"""Headless v2.0 architecture, 10k-clip benchmark, and AST dependency guardrail tests (stdlib unittest + pytest compatible)."""

from __future__ import annotations

import ast
import json
import os
import py_compile
import tempfile
import time
import unittest
from pathlib import Path
from typing import Any

from clip_renamer.adapters.cli import build_parser
from clip_renamer.adapters.mcp_server import build_tool_catalog
from clip_renamer.adapters.mcp_setup import run_mcp_setup, strip_jsonc
from clip_renamer.core.errors import ConfirmationRequiredError
from clip_renamer.core.facade import ClipRenamerCore
from clip_renamer.domain.clip import Clip, ClipEdit, DomainValidationError, RenameOptions
from clip_renamer.domain.identity import extract_clip_id, is_valid_clip_id, mint_clip_id
from clip_renamer.domain.template import CANONICAL_PATTERN, PENDING_CLIP_ID_PLACEHOLDER, TemplateEngine
from clip_renamer.storage.data_dir import DataDirectory

REPO_ROOT = Path(__file__).resolve().parents[2]


class FakeTmdbTransport:
    def has_credentials(self) -> bool:
        return True

    def get_json(self, path: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        if path == "/search/person":
            q = str((params or {}).get("query") or "").lower()
            if "pooja" in q or "hegde" in q:
                return {
                    "results": [
                        {
                            "id": 53975,
                            "name": "Pooja Hegde",
                            "gender": 1,
                            "popularity": 45.0,
                            "profile_path": "/pooja.jpg",
                        },
                        {"id": 99999, "name": "Male Actor", "gender": 2, "popularity": 90.0, "profile_path": ""},
                    ]
                }
            return {"results": []}
        if path == "/search/multi":
            return {
                "results": [
                    {
                        "id": 1001,
                        "media_type": "movie",
                        "title": "War 2",
                        "release_date": "2025-08-14",
                        "poster_path": "/w2.jpg",
                    }
                ]
            }
        if path == "/movie/1001":
            return {
                "id": 1001,
                "title": "War 2",
                "release_date": "2025-08-14",
                "poster_path": "/w2.jpg",
                "credits": {
                    "cast": [
                        {"id": 53975, "name": "Pooja Hegde", "gender": 1, "order": 1, "character": "Lead"},
                        {"id": 77777, "name": "Lead Actor", "gender": 2, "order": 0, "character": "Hero"},
                    ]
                },
            }
        return {"results": []}

    def download_image(self, image_path: str, size: str = "w185") -> bytes | None:
        return b"FAKEJPEG"


class TestDomainAndTemplate(unittest.TestCase):
    def test_clip_validation_and_explicit_clearing(self) -> None:
        cid = mint_clip_id()
        self.assertTrue(is_valid_clip_id(cid))
        clip = Clip(
            clip_id=cid,
            current_path="/tmp/test.mkv",
            original_path="/tmp/test.mkv",
            original_basename="test",
            filename="test.mkv",
            movie_title="War 2",
            year=2025,
            platform="amzn",
            standard="webdl",
            resolution="1080p",
            media_format="hdr10",
            cast=("HN7", "HN7", "TMDB53975"),
        )
        self.assertEqual(clip.platform, "AMZN")
        self.assertEqual(clip.standard, "WEB-DL")
        self.assertEqual(clip.media_format, "HDR10")
        self.assertEqual(clip.cast, ("HN7", "TMDB53975"))

        # Explicit clearing must NOT resurrect stale fields
        cleared = clip.with_edit(ClipEdit(platform="", standard="", cast=(), year=None))
        self.assertEqual(cleared.platform, "")
        self.assertEqual(cleared.standard, "")
        self.assertEqual(cleared.cast, ())
        self.assertIsNone(cleared.year)
        self.assertEqual(cleared.revision, clip.revision + 1)

        with self.assertRaises(DomainValidationError):
            clip.with_edit(ClipEdit(year=1700))

    def test_template_deterministic_preview_and_filename_budget(self) -> None:
        clip = Clip(
            clip_id="",
            current_path="/tmp/sample.mkv",
            original_path="/tmp/sample.mkv",
            original_basename="sample",
            filename="sample.mkv",
            movie_title="CON",
            year=2025,
            resolution="2160p",
            media_format="DOVI",
            platform="JHS",
            standard="WEB-DL",
            scene_tag="A" * 300,
        )
        p1 = TemplateEngine.render(clip, CANONICAL_PATTERN)
        p2 = TemplateEngine.render(clip, CANONICAL_PATTERN)
        self.assertEqual(p1, p2)  # Never mints random ID on preview
        self.assertIn(".JHS.WEB-DL.", p1)
        self.assertIn(PENDING_CLIP_ID_PLACEHOLDER, p1)
        self.assertTrue(p1.endswith(f".{PENDING_CLIP_ID_PLACEHOLDER}.mkv"))
        self.assertLessEqual(len(p1), 240)


class TestCoreAndStorageLifecycle(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp_path = Path(self._tmp.name)
        self.data_dir = DataDirectory(self.tmp_path / "data")
        self.core = ClipRenamerCore(
            data_dir=self.data_dir,
            tmdb_transport=FakeTmdbTransport(),
            seed_if_empty=True,
        )

    def tearDown(self) -> None:
        self.core.close()
        self._tmp.cleanup()

    def test_seed_actresses_sanitized(self) -> None:
        actresses = self.core.catalog.list_all()
        self.assertGreater(len(actresses), 100)
        for a in actresses:
            self.assertNotIn("VampDued", a.local_photo)

    def test_stage_edit_rename_undo_reapply_end_to_end(self) -> None:
        clip_dir = self.tmp_path / "clips"
        clip_dir.mkdir()
        f1 = clip_dir / "RawClip_01.mkv"
        f1.write_bytes(b"video-bytes")

        staged = self.core.store.stage_files([str(f1)], actor="gui")
        self.assertEqual(len(staged), 1)
        cid = staged[0].clip_id
        self.assertTrue(is_valid_clip_id(cid))

        # Edit metadata & verify journal undo/redo
        self.core.store.edit_clips(
            {cid: ClipEdit(movie_title="War 2", year=2025, platform="jhs", standard="webdl", scene_tag="Intro")}
        )
        edited = self.core.store.get_clip(cid)
        assert edited is not None
        self.assertEqual(edited.platform, "JHS")
        self.assertEqual(edited.standard, "WEB-DL")
        self.assertEqual(edited.movie_title, "War 2")

        self.core.store.undo()
        reverted = self.core.store.get_clip(cid)
        assert reverted is not None
        self.assertEqual(reverted.platform, "")
        self.assertEqual(reverted.standard, "")

        self.core.store.redo()
        redone = self.core.store.get_clip(cid)
        assert redone is not None
        self.assertEqual(redone.platform, "JHS")
        self.assertEqual(redone.standard, "WEB-DL")

        # Execute rename with NFO + verify Clip ID preserved in filename
        self.core.store.update_recipe(RenameOptions(template_pattern=CANONICAL_PATTERN, generate_nfo=True))
        plan = self.core.store.plan_rename(check_disk=True)
        self.assertEqual(plan.counts["will-rename"], 1)
        res = self.core.store.execute_rename(plan, actor="gui")
        self.assertEqual(res.renamed, 1)
        assert res.journal_id is not None

        renamed_clip = self.core.store.get_clip(cid)
        assert renamed_clip is not None
        self.assertTrue(os.path.isfile(renamed_clip.current_path))
        self.assertEqual(extract_clip_id(renamed_clip.filename), cid)
        nfo = os.path.splitext(renamed_clip.current_path)[0] + ".nfo"
        self.assertTrue(os.path.isfile(nfo))

        # Undo rename batch -> original path restored, NFO removed, Clip ID unchanged
        undo_res = self.core.store.undo(res.journal_id)
        self.assertEqual(undo_res.reverted, 1)
        self.assertTrue(f1.is_file())
        self.assertFalse(os.path.exists(nfo))
        after_undo = self.core.store.get_clip(cid)
        assert after_undo is not None
        self.assertEqual(after_undo.clip_id, cid)
        self.assertEqual(after_undo.current_path, str(f1))

        # Re-apply rename batch -> renamed path restored
        redo_res = self.core.store.redo(res.journal_id)
        self.assertEqual(redo_res.reverted, 1)
        self.assertTrue(os.path.isfile(renamed_clip.current_path))

    def test_cross_connection_pragma_data_version_sync(self) -> None:
        # Second connection simulates CLI/MCP editing the active workspace
        other = ClipRenamerCore(data_dir=self.data_dir, seed_if_empty=False)
        try:
            f = self.tmp_path / "ext.mkv"
            f.write_bytes(b"abc")
            other.invoke_command("clips.stage", paths=[str(f)], actor="mcp")
        finally:
            other.close()

        self.assertTrue(self.core.store.sync_external_changes())
        self.assertEqual(len(self.core.store.clip_ids), 1)
        self.assertFalse(self.core.store.sync_external_changes())

    def test_confirm_gate_and_tmdb_enrichment(self) -> None:
        with self.assertRaises(ConfirmationRequiredError):
            self.core.invoke_command("rename.execute", confirm=False)

        hits = self.core.tmdb.search_person("pooja hedge", female_only=True)
        self.assertTrue(any(h.name == "Pooja Hegde" for h in hits))
        self.assertFalse(any(h.name == "Male Actor" for h in hits))

        movie = self.core.tmdb.get_movie_with_cast(1001, "movie")
        self.assertEqual(movie.title, "War 2")
        self.assertEqual(len(movie.female_cast), 1)

    def test_10k_clips_storage_and_plan_benchmark(self) -> None:
        clips = [
            Clip(
                clip_id=mint_clip_id(),
                current_path=f"/media/dir_{i % 20}/clip_{i}.mkv",
                original_path=f"/media/dir_{i % 20}/clip_{i}.mkv",
                original_basename=f"clip_{i}",
                filename=f"clip_{i}.mkv",
                movie_title=f"Movie {i % 250}",
                year=2020 + (i % 6),
                resolution="1080p",
                media_format="HDR10",
                platform="JHS",
                standard="WEB-DL",
                scene_tag=f"Scene {i}",
                cast=("HN7",),
            )
            for i in range(10_000)
        ]

        t0 = time.perf_counter()
        self.core.clip_repo.upsert_many(clips)
        found, total = self.core.clip_repo.search("Movie 42", limit=50)
        storage_ms = (time.perf_counter() - t0) * 1000
        self.assertGreater(total, 0)
        self.assertGreater(len(found), 0)
        self.assertLess(storage_ms, 5000, f"10k upsert+FTS5 took {storage_ms:.1f}ms")

        t1 = time.perf_counter()
        plan = self.core.planner.plan_batch(
            clips,
            RenameOptions(template_pattern=CANONICAL_PATTERN),
            check_disk=False,
        )
        plan_ms = (time.perf_counter() - t1) * 1000
        self.assertEqual(plan.counts["total"], 10_000)
        self.assertEqual(plan.counts["duplicate-name"], 0)
        self.assertLess(plan_ms, 3000, f"10k plan_batch took {plan_ms:.1f}ms")


class TestAdaptersAndGuardrails(unittest.TestCase):
    def test_cli_and_mcp_auto_binding(self) -> None:
        parser = build_parser()
        ns = parser.parse_args(["workspace-list"])
        self.assertEqual(ns._spec.name, "workspace.list")

        catalog = build_tool_catalog()
        names = {t["name"] for t in catalog}
        self.assertIn("workspace_list", names)
        self.assertIn("rename_execute", names)
        self.assertNotIn("clip_publish", names)
        for t in catalog:
            self.assertNotIn("instance_id", t["parameters"])

    def test_jsonc_preserves_commas_in_strings_and_forwards_data_dir(self) -> None:
        raw = '{"msg": "hello,}", // comment\n "a": [1, 2,],}'
        parsed = json.loads(strip_jsonc(raw))
        self.assertEqual(parsed["msg"], "hello,}")
        self.assertEqual(parsed["a"], [1, 2])

        portable_dir = Path("/custom/portable")
        res = run_mcp_setup(data_dir=portable_dir, print_only=True)
        args = res["snippet"]["mcpServers"]["clip-renamer"]["args"]
        self.assertIn("--data-dir", args)
        self.assertIn(str(portable_dir), args)

    def test_headless_core_has_zero_pyside6_and_all_files_compile(self) -> None:
        for sub in ("domain", "storage", "core"):
            for py in (REPO_ROOT / "clip_renamer" / sub).rglob("*.py"):
                tree = ast.parse(py.read_text(encoding="utf-8"), filename=str(py))
                for node in ast.walk(tree):
                    if isinstance(node, ast.Import):
                        for alias in node.names:
                            self.assertFalse(alias.name.startswith("PySide6"), f"PySide6 in {py}")
                    elif isinstance(node, ast.ImportFrom) and node.module:
                        self.assertFalse(node.module.startswith("PySide6"), f"PySide6 in {py}")

        for py in (REPO_ROOT / "clip_renamer").rglob("*.py"):
            py_compile.compile(str(py), doraise=True)


if __name__ == "__main__":
    unittest.main()
