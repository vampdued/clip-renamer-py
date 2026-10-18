"""tests/test_template_engine.py — Unit and integration tests for template engine and subfolder batch execution."""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from template_engine import (
    TemplateEngine,
    FACTORY_PRESETS,
    apply_modifier,
    clean_smart_separators,
    sanitize_path_component,
)
from rename_engine import (
    RenameEngine,
    RenameOptions,
    VideoFile,
)
from database.actress_repo import ActressModel, ActressRepository
from database.connection import AppDatabase
from database.history_repo import HistoryRepository


# ---------------------------------------------------------------- Modifier Tests ---


def test_apply_modifier_dot():
    assert apply_modifier("The Dark Knight", "dot") == "The.Dark.Knight"
    assert apply_modifier("War   2__Part 1", "dot") == "War.2.Part.1"


def test_apply_modifier_space():
    assert apply_modifier("The.Dark.Knight", "space") == "The Dark Knight"
    assert apply_modifier("War_2.Part.1", "space") == "War 2 Part 1"


def test_apply_modifier_clean():
    assert apply_modifier('Bad:Title*With?Chars', "clean") == "BadTitleWithChars"


def test_apply_modifier_case():
    assert apply_modifier("action scene", "upper") == "ACTION SCENE"
    assert apply_modifier("ACTION SCENE", "lower") == "action scene"
    assert apply_modifier("the dark knight", "title") == "The Dark Knight"


def test_apply_modifier_empty_or_none():
    assert apply_modifier("", "dot") == ""
    assert apply_modifier("hello", None) == "hello"


# ---------------------------------------------------------------- Separator Collapse Tests ---


def test_clean_smart_separators_empty_scene_and_format():
    # Canonical pattern with no scene and no media format should not produce double dots or dangling dots
    raw = "War.2.2025.2160p.NF.HN7...mkv"
    cleaned = clean_smart_separators(raw)
    assert cleaned == "War.2.2025.2160p.NF.HN7.mkv"


def test_clean_smart_separators_empty_brackets():
    raw = "War 2 (2025) - [] [2160p].mkv"
    cleaned = clean_smart_separators(raw)
    assert "[]" not in cleaned


def test_clean_smart_separators_dangling_dash():
    raw = "War 2 (2025) -  - Fight.mkv"
    cleaned = clean_smart_separators(raw)
    assert cleaned == "War 2 (2025) - Fight.mkv"

    raw_trailing = "War 2 (2025) - .mkv"
    cleaned_trailing = clean_smart_separators(raw_trailing)
    assert cleaned_trailing == "War 2 (2025).mkv"


# ---------------------------------------------------------------- Sanitization Tests ---


def test_sanitize_path_component():
    assert sanitize_path_component("Illegal:Chars?Here*") == "IllegalCharsHere"
    assert sanitize_path_component("CON") == "_CON"
    assert sanitize_path_component("nul") == "_nul"
    assert sanitize_path_component("  Folder Name. ") == "Folder Name"


# ---------------------------------------------------------------- TemplateEngine Render Tests ---


def test_render_canonical_matches_default():
    rendered = TemplateEngine.render(
        pattern=FACTORY_PRESETS["Canonical (Default)"],
        movie="War 2",
        year=2025,
        resolution="2160p",
        source="NF",
        heroine_codes=["HN7"],
        scene_tag="Climax",
        ext=".mkv",
        media_format="DOVI",
    )
    assert rendered == "War.2.2025.2160p.NF.HN7.Climax.DOVI.mkv"


def test_render_canonical_with_empty_scene_and_format():
    rendered = TemplateEngine.render(
        pattern=FACTORY_PRESETS["Canonical (Default)"],
        movie="War 2",
        year=2025,
        resolution="2160p",
        source="NF",
        heroine_codes=["HN7"],
        scene_tag="",
        ext=".mkv",
        media_format="",
    )
    assert rendered == "War.2.2025.2160p.NF.HN7.mkv"


def test_render_plex_movie_library():
    rendered = TemplateEngine.render(
        pattern=FACTORY_PRESETS["Plex Movie Library"],
        movie="War.2",
        year=2025,
        resolution="2160p",
        source="NF",
        heroine_codes=["HN7"],
        scene_tag="Kiara Intro",
        ext=".mkv",
    )
    expected = os.path.normpath("War 2 (2025)/War 2 (2025) - Kiara Intro [2160p NF HN7].mkv")
    assert os.path.normpath(rendered) == expected


def test_render_jellyfin_scene_collection():
    rendered = TemplateEngine.render(
        pattern=FACTORY_PRESETS["Jellyfin Scene Collection"],
        movie="Inception",
        year=2010,
        resolution="1080p",
        source="AMZN",
        heroine_codes=["HN12"],
        scene_tag="Hallway Fight",
        ext=".mp4",
    )
    expected = os.path.normpath("Inception (2010)/Inception.2010.1080p.HN12.Hallway.Fight.mp4")
    assert os.path.normpath(rendered) == expected


def test_render_scene_first():
    rendered = TemplateEngine.render(
        pattern=FACTORY_PRESETS["Scene-First"],
        movie="Inception",
        year=2010,
        resolution="1080p",
        source="AMZN",
        heroine_codes=["HN12"],
        scene_tag="Dream sequence",
        ext=".mkv",
    )
    assert rendered == "Dream sequence - Inception (2010) [1080p - HN12].mkv"


def test_render_clean_space():
    rendered = TemplateEngine.render(
        pattern=FACTORY_PRESETS["Clean Space"],
        movie="Inception",
        year=2010,
        resolution="1080p",
        source="AMZN",
        heroine_codes=["HN12"],
        scene_tag="Dream",
        ext=".mkv",
    )
    assert rendered == "Inception (2010) - HN12 - Dream [1080p].mkv"


# ---------------------------------------------------------------- RenameEngine Batch Integration Tests ---


def test_rename_engine_subfolder_creation_and_undo(tmp_path):
    # Setup source directory and clip
    src_dir = tmp_path / "incoming"
    src_dir.mkdir()
    clip_file = src_dir / "raw_clip.mkv"
    clip_file.write_text("dummy media content")

    video = VideoFile(str(clip_file))
    video.movie_name = "Interstellar"
    video.year = "2014"
    video.source = "NF"
    video.scene_tag = "Docking"
    video.media_info = {"resolution": "2160p", "media_format": "HDR10"}

    actress_db = AppDatabase(str(tmp_path / "actresses.db"))
    actress_repo = ActressRepository(actress_db)
    actress_repo.upsert(ActressModel(canonical_name="Anne Hathaway", code="HN10"))
    engine = RenameEngine(
        actress_repo=actress_repo,
        history_repo=HistoryRepository(AppDatabase(str(tmp_path / "test.db"))),
    )

    # Use Plex template with subfolder
    opts = RenameOptions(
        template_pattern="{movie:space} ({year})/{movie:space} - {scene:space}{ext}",
    )

    plan = engine.plan_batch([video], opts)
    assert len(plan.items) == 1
    expected_subpath = os.path.normpath(os.path.join(str(src_dir), "Interstellar (2014)", "Interstellar - Docking.mkv"))
    assert os.path.normpath(plan.items[0].dst_path) == expected_subpath

    # Execute batch
    res = engine.execute_plan(plan, opts)
    assert res.renamed == 1
    assert os.path.exists(expected_subpath)
    assert not os.path.exists(str(clip_file))

    # Verify directory was automatically created
    subfolder = os.path.join(str(src_dir), "Interstellar (2014)")
    assert os.path.isdir(subfolder)

    # Undo batch by stable id (single history store: the repository)
    batch_id = engine.history_repo.as_legacy_history()[-1]["id"]
    undo_res = engine.undo_batch(batch_id)
    assert undo_res.success_count == 1
    assert os.path.exists(str(clip_file))
    assert not os.path.exists(expected_subpath)

    # Subfolder should be cleaned up because it became empty
    assert not os.path.exists(subfolder)
