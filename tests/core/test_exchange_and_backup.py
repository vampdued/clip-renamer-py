"""Comprehensive tests for Data Backup, Restore, and Portable Exchange (Core, CLI, MCP)."""

from __future__ import annotations

import csv
import json
import zipfile
from pathlib import Path

import pytest

from clip_renamer.adapters.cli import build_parser, run_cli
from clip_renamer.adapters.mcp_server import build_tool_catalog
from clip_renamer.core.errors import ConfirmationRequiredError, ValidationError
from clip_renamer.core.facade import ClipRenamerCore
from clip_renamer.domain.clip import Actress, Clip
from clip_renamer.domain.identity import mint_clip_id
from clip_renamer.storage.data_dir import DataDirectory


def _make_core(root: Path, *, seed: bool = False) -> ClipRenamerCore:
    return ClipRenamerCore(data_dir=DataDirectory(root), seed_if_empty=seed)


def test_backup_create_and_restore_roundtrip(tmp_path: Path) -> None:
    core = _make_core(tmp_path / "data")
    try:
        # Populate DB, settings, and cached media
        (core.data_dir.tmdb_photos_dir / "pooja.jpg").write_bytes(b"PHOTO1")
        (core.data_dir.thumbnails_dir / "thumb.jpg").write_bytes(b"THUMB1")
        core.config.custom_templates["Studio"] = "{movie:dot}.{clip_id}{ext}"
        core.config.theme = "dark"
        core.settings_store.save(core.config)

        core.catalog.upsert(
            Actress(id=None, canonical_name="Pooja Hegde", code="TMDB53975", tmdb_id=53975, aliases=("pooja",))
        )
        cid = mint_clip_id()
        media_file = tmp_path / "sample.mkv"
        media_file.write_bytes(b"VIDEO")
        core.store.stage_files([str(media_file)], actor="test")
        staged = core.store.ordered_clips()[0]
        assert staged.clip_id != cid

        # Backup without media
        bak_min = tmp_path / "backup_min.zip"
        res_min = core.invoke_command("backup.create", output_path=str(bak_min), include_media=False)
        assert res_min["includes_media"] is False
        assert res_min["media_files"] == 0
        with zipfile.ZipFile(bak_min, "r") as zf:
            names = set(zf.namelist())
            assert {"manifest.json", "clip_renamer.db", "settings.json"} <= names
            assert not any(n.startswith("media/") for n in names)

        # Backup with media
        bak_full = tmp_path / "backup_full.zip"
        res_full = core.invoke_command("backup.create", output_path=str(bak_full), include_media=True)
        assert res_full["includes_media"] is True
        assert res_full["media_files"] == 2

        # Mutate live state so restore must roll it back cleanly
        core.catalog.upsert(Actress(id=None, canonical_name="Extra Person", code="EXTRA1"))
        core.config.theme = "light"
        core.settings_store.save(core.config)
        (core.data_dir.tmdb_photos_dir / "pooja.jpg").unlink()

        with pytest.raises(ConfirmationRequiredError):
            core.invoke_command("backup.restore", confirm=False, input_path=str(bak_full))

        restored = core.invoke_command("backup.restore", confirm=True, input_path=str(bak_full), restore_media=True)
        assert restored["media_restored"] == 2
        assert (core.data_dir.root / "clip_renamer.db.pre_restore.bak").is_file()
        assert (core.data_dir.root / "settings.json.pre_restore.bak").is_file()
        assert (core.data_dir.tmdb_photos_dir / "pooja.jpg").read_bytes() == b"PHOTO1"
        assert core.config.theme == "dark"
        assert core.config.custom_templates["Studio"] == "{movie:dot}.{clip_id}{ext}"
        assert core.catalog.get_by_code("EXTRA1") is None
        assert core.catalog.get_by_code("TMDB53975") is not None
        assert len(core.store.ordered_clips()) == 1
    finally:
        core.close()


def test_backup_restore_rejects_unsafe_zip_and_bad_db(tmp_path: Path) -> None:
    core = _make_core(tmp_path / "data")
    try:
        slip_zip = tmp_path / "slip.zip"
        with zipfile.ZipFile(slip_zip, "w") as zf:
            zf.writestr("../escape.txt", "bad")
        with pytest.raises(ValidationError, match="Unsafe path"):
            core.invoke_command("backup.restore", confirm=True, input_path=str(slip_zip))

        bad_db_zip = tmp_path / "bad_db.zip"
        with zipfile.ZipFile(bad_db_zip, "w") as zf:
            zf.writestr("manifest.json", json.dumps({"format": "clip-renamer-backup", "schema_version": 1}))
            zf.writestr("clip_renamer.db", b"not a sqlite file")
        with pytest.raises(ValidationError):
            core.invoke_command("backup.restore", confirm=True, input_path=str(bad_db_zip))
    finally:
        core.close()


def test_portable_exchange_export_json_and_csv(tmp_path: Path) -> None:
    core = _make_core(tmp_path / "data")
    try:
        core.catalog.upsert(
            Actress(
                id=None,
                canonical_name="Pooja Hegde",
                code="TMDB53975",
                tmdb_id=53975,
                aliases=("pooja", "hegde"),
                is_favorite=True,
                tags=("lead",),
            )
        )
        core.catalog.upsert(Actress(id=None, canonical_name="Unused Star", code="UN1"))
        core.config.custom_templates["Compact"] = "{movie}.{clip_id}{ext}"
        core.settings_store.save(core.config)

        cid1 = mint_clip_id()
        cid2 = mint_clip_id()
        core.clip_repo.upsert_many(
            [
                Clip(
                    clip_id=cid1,
                    current_path=str(tmp_path / "a.mkv"),
                    original_path=str(tmp_path / "a.mkv"),
                    original_basename="a",
                    filename="a.mkv",
                    movie_title="Fighter",
                    year=2024,
                    cast=("TMDB53975",),
                ),
                Clip(
                    clip_id=cid2,
                    current_path=str(tmp_path / "b.mkv"),
                    original_path=str(tmp_path / "b.mkv"),
                    original_basename="b",
                    filename="b.mkv",
                    movie_title="Other",
                    year=2023,
                ),
            ]
        )
        ws2 = core.store.create_workspace("Work2", activate=True)
        core.workspace_repo.set_clip_ids(ws2.id, [cid1])
        core.store._reload_from_db()

        # Filtered export: workspace scope + referenced cast only
        json_out = tmp_path / "export_ws.json"
        res = core.invoke_command(
            "exchange.export",
            output_path=str(json_out),
            format="json",
            scope="workspace",
            referenced_cast_only=True,
        )
        assert res["counts"] == {"actresses": 1, "clips": 1, "templates": 1, "workspaces": 1}
        bundle = json.loads(json_out.read_text(encoding="utf-8"))
        assert bundle["schema_version"] == 1
        assert bundle["actresses"][0]["code"] == "TMDB53975"
        assert bundle["clips"][0]["clip_id"] == cid1
        assert bundle["clips"][0]["cast_resolved"] == [
            {"code": "TMDB53975", "canonical_name": "Pooja Hegde", "tmdb_id": 53975}
        ]

        # CSV export for clips
        csv_clips = tmp_path / "clips.csv"
        core.invoke_command("exchange.export", output_path=str(csv_clips), format="csv", sections=["clips"])
        rows = list(csv.DictReader(csv_clips.open(encoding="utf-8")))
        assert len(rows) == 2
        row1 = next(r for r in rows if r["clip_id"] == cid1)
        assert row1["cast_codes"] == "TMDB53975"
        assert row1["cast_names"] == "Pooja Hegde"

        # CSV export for actresses
        csv_cast = tmp_path / "cast.csv"
        core.invoke_command("exchange.export", output_path=str(csv_cast), format="csv", sections=["actresses"])
        crows = list(csv.DictReader(csv_cast.open(encoding="utf-8")))
        assert len(crows) == 2

        # Multi-section CSV export is rejected clearly
        with pytest.raises(ValidationError, match="CSV export supports"):
            core.invoke_command(
                "exchange.export",
                output_path=str(tmp_path / "bad.csv"),
                format="csv",
                sections=["actresses", "clips"],
            )
    finally:
        core.close()


def test_portable_exchange_import_merge_conflicts_and_seed_compatibility(tmp_path: Path) -> None:
    src_core = _make_core(tmp_path / "src")
    dst_core = _make_core(tmp_path / "dst")
    try:
        # Source has actress, clip, template, and workspace
        src_core.catalog.upsert(
            Actress(
                id=None,
                canonical_name="Pooja Hegde",
                code="TMDB53975",
                tmdb_id=53975,
                aliases=("hegde", "pooja h"),
                known_for="Ala Vaikunthapurramuloo",
                tags=("telugu",),
            )
        )
        cid_shared = mint_clip_id()
        cid_conflict = mint_clip_id()
        local_clip_file = tmp_path / "present.mkv"
        local_clip_file.write_bytes(b"123")
        src_core.clip_repo.upsert_many(
            [
                Clip(
                    clip_id=cid_shared,
                    current_path=str(tmp_path / "absent_on_dst.mkv"),
                    original_path=str(tmp_path / "absent_on_dst.mkv"),
                    original_basename="absent_on_dst",
                    filename="absent_on_dst.mkv",
                    movie_title="War 2",
                    year=2025,
                    cast=("TMDB53975",),
                ),
                Clip(
                    clip_id=cid_conflict,
                    current_path=str(local_clip_file),
                    original_path=str(local_clip_file),
                    original_basename="present",
                    filename="present.mkv",
                    movie_title="Conflict Movie",
                ),
            ]
        )
        src_core.config.custom_templates["SharedTpl"] = "{movie}.{clip_id}{ext}"
        src_core.settings_store.save(src_core.config)
        ws = src_core.store.create_workspace("Action", activate=True)
        src_core.workspace_repo.set_clip_ids(ws.id, [cid_shared, cid_conflict])

        export_file = tmp_path / "bundle.json"
        src_core.invoke_command("exchange.export", output_path=str(export_file))

        # Destination already has:
        # 1) Same actress by tmdb_id with legacy code HN7 & is_favorite=True (tests merge + code preservation)
        dst_core.catalog.upsert(
            Actress(
                id=None,
                canonical_name="Pooja Hegde",
                code="HN7",
                tmdb_id=53975,
                aliases=("pooja",),
                is_favorite=True,
                tags=("fav",),
            )
        )
        # 2) A different clip_id owning local_clip_file's path_key (tests path_key collision reporting)
        existing_cid = mint_clip_id()
        dst_core.clip_repo.upsert_many(
            [
                Clip(
                    clip_id=existing_cid,
                    current_path=str(local_clip_file),
                    original_path=str(local_clip_file),
                    original_basename="present",
                    filename="present.mkv",
                    movie_title="Local Owner",
                )
            ]
        )
        # 3) Existing template & workspace with same name
        dst_core.config.custom_templates["SharedTpl"] = "{movie:dot}.{clip_id}{ext}"
        dst_core.settings_store.save(dst_core.config)
        dst_core.store.create_workspace("Action", activate=False)

        # Dry-run works without confirm=True and writes nothing
        preview = dst_core.invoke_command("exchange.import", input_path=str(export_file), dry_run=True)
        assert preview["dry_run"] is True
        assert preview["actresses"]["merged"] == 1
        assert preview["clips"]["imported"] == 1
        assert preview["clips"]["missing_marked"] == 1
        assert len(preview["clips"]["conflicts"]) == 1
        assert dst_core.clip_repo.get(cid_shared) is None

        # Confirm gate enforced when dry_run=False
        with pytest.raises(ConfirmationRequiredError):
            dst_core.invoke_command("exchange.import", confirm=False, input_path=str(export_file), dry_run=False)

        # Actual import
        report = dst_core.invoke_command("exchange.import", confirm=True, input_path=str(export_file), dry_run=False)
        assert report["dry_run"] is False
        assert report["actresses"]["merged"] == 1
        merged_act = dst_core.catalog.get_by_code("HN7")
        assert merged_act is not None
        assert merged_act.is_favorite is True
        assert merged_act.known_for == "Ala Vaikunthapurramuloo"
        assert "pooja h" in merged_act.aliases
        assert set(merged_act.tags) == {"fav", "telugu"}

        imported_clip = dst_core.clip_repo.get(cid_shared)
        assert imported_clip is not None
        assert imported_clip.missing is True
        assert dst_core.clip_repo.get(cid_conflict) is None
        assert len(report["clips"]["conflicts"]) == 1

        # Template preserved, colliding workspace renamed & missing clip reported
        assert dst_core.config.custom_templates["SharedTpl"] == "{movie:dot}.{clip_id}{ext}"
        assert report["workspaces"]["renamed"] >= 1
        ws_names = {w.name for w in dst_core.workspace_repo.list_all()}
        assert "Action (Imported)" in ws_names
        imported_ws = dst_core.workspace_repo.get_by_name("Action (Imported)")
        assert imported_ws is not None
        assert dst_core.workspace_repo.get_clip_ids(imported_ws.id) == [cid_shared]
        assert report["workspaces"]["unresolved_clips"][0]["missing_clip_ids"] == [cid_conflict]

        # Direct seed_actresses.json list import compatibility
        seed_like = tmp_path / "seed_like.json"
        seed_like.write_text(
            json.dumps([{"canonical_name": "Kiara Advani", "code": "TMDB1440284", "aliases": ["kiara"]}]),
            encoding="utf-8",
        )
        seed_res = dst_core.invoke_command("exchange.import", confirm=True, input_path=str(seed_like))
        assert seed_res["actresses"]["imported"] == 1
        assert dst_core.catalog.get_by_code("TMDB1440284") is not None
    finally:
        src_core.close()
        dst_core.close()


def test_cli_and_mcp_bindings_for_backup_and_exchange(tmp_path: Path, capsys) -> None:
    parser = build_parser()
    for cli_cmd in ("backup-create", "backup-restore", "exchange-export", "exchange-import"):
        ns = parser.parse_args(
            [cli_cmd, "--output-path" if "create" in cli_cmd or "export" in cli_cmd else "--input-path", "x"]
        )
        assert ns._spec.name == cli_cmd.replace("-", ".")

    catalog = {t["name"]: t for t in build_tool_catalog()}
    assert {"backup_create", "backup_restore", "exchange_export", "exchange_import"} <= set(catalog.keys())
    assert "confirm" in catalog["backup_restore"]["parameters"]
    assert "confirm" in catalog["exchange_import"]["parameters"]

    # End-to-end CLI export + dry-run import
    data_dir = tmp_path / "cli_data"
    out_json = tmp_path / "cli_export.json"
    rc = run_cli(
        ["--data-dir", str(data_dir), "catalog-upsert", "--canonical-name", "CLI Performer One", "--code", "CPO1"]
    )
    assert rc == 0
    rc = run_cli(
        ["--data-dir", str(data_dir), "exchange-export", "--output-path", str(out_json), "--sections", "actresses"]
    )
    assert rc == 0
    rc = run_cli(["--data-dir", str(data_dir), "exchange-import", "--input-path", str(out_json), "--dry-run"])
    assert rc == 0
    capsys.readouterr()
