"""tests/test_template_engine.py — Unit and integration tests for template engine and subfolder batch execution."""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import clip_identity
from template_engine import (
    TemplateEngine,
    FACTORY_PRESETS,
    apply_modifier,
    clean_smart_separators,
    normalize_pattern,
    sanitize_path_component,
)
from rename_engine import (
    RenameEngine,
    RenameOptions,
    VideoFile,
)
from database.actress_repo import ActressModel, ActressRepository
from database.connection import AppDatabase
from database.clip_repo import ClipRepository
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


CLIP_ID = "cr_7k3m2q9xrt"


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
        clip_id=CLIP_ID,
    )
    assert rendered == f"War.2.2025.2160p.NF.DOVI.Climax.{CLIP_ID}.mkv"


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
        clip_id=CLIP_ID,
    )
    assert rendered == f"War.2.2025.2160p.NF.{CLIP_ID}.mkv"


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
        clip_id=CLIP_ID,
    )
    expected = os.path.normpath(f"War 2 (2025)/War 2 (2025) - Kiara Intro [2160p NF].{CLIP_ID}.mkv")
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
        clip_id=CLIP_ID,
    )
    expected = os.path.normpath(f"Inception (2010)/Inception.2010.1080p.Hallway.Fight.{CLIP_ID}.mp4")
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
        clip_id=CLIP_ID,
    )
    assert rendered == f"Dream sequence - Inception (2010) [1080p].{CLIP_ID}.mkv"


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
        clip_id=CLIP_ID,
    )
    assert rendered == f"Inception (2010) - Dream [1080p].{CLIP_ID}.mkv"


# ---------------------------------------------------------------- Clip ID Tests ---


def test_canonical_preview_without_id_mints_a_valid_terminal_id():
    rendered = TemplateEngine.render(
        pattern=FACTORY_PRESETS["Canonical (Default)"],
        movie="War 2",
        year=2025,
        resolution="2160p",
        source="NF",
        scene_tag="Climax",
        ext=".mkv",
        media_format="DOVI",
    )
    minted = clip_identity.extract_clip_id(rendered)
    assert minted is not None
    assert clip_identity.is_valid_clip_id(minted)
    assert rendered.rsplit(".", 2)[1] == minted


def test_every_factory_preset_places_the_id_last_and_drops_heroines():
    for name, pattern in FACTORY_PRESETS.items():
        assert "{clip_id}" in pattern, name
        assert "{heroines}" not in pattern, name
        rendered = TemplateEngine.render(
            pattern=pattern,
            movie="War 2",
            year=2025,
            resolution="2160p",
            source="NF",
            heroine_codes=["HN7"],
            scene_tag="Climax",
            ext=".mkv",
            media_format="DOVI",
            clip_id=CLIP_ID,
        )
        stem = os.path.splitext(os.path.basename(rendered))[0]
        assert stem.rsplit(".", 1)[-1] == CLIP_ID, (name, rendered)
        assert "HN7" not in rendered, name


def test_custom_pattern_that_omits_or_misplaces_the_id_is_normalized():
    omitted = normalize_pattern("{movie:dot}.{year}{ext}")
    assert omitted == "{movie:dot}.{year}.{clip_id}{ext}"
    misplaced = normalize_pattern("{clip_id}/{movie:dot}.{year}{ext}")
    assert misplaced == "{movie:dot}.{year}.{clip_id}{ext}"
    duplicate = normalize_pattern("{movie}.{clip_id}.{year}.{clip_id:upper}{ext}")
    assert duplicate == "{movie}.{year}.{clip_id}{ext}"
    after_ext = normalize_pattern("{movie}{ext}{year}")
    assert after_ext == "{movie}{year}.{clip_id}{ext}"
    literal_ext = normalize_pattern("{movie}.mkv")
    assert literal_ext == "{movie}.{clip_id}.mkv"

    rendered = TemplateEngine.render(
        pattern="{clip_id}/{movie:dot}.{year}{ext}",
        movie="War 2",
        year=2025,
        ext=".mkv",
        clip_id=CLIP_ID,
    )
    assert rendered == f"War.2.2025.{CLIP_ID}.mkv"
    assert rendered.count(CLIP_ID) == 1

    moved_ext = TemplateEngine.render(
        pattern="{movie:dot}.{ext}{year}",
        movie="War 2",
        year=2025,
        ext=".mkv",
        clip_id=CLIP_ID,
    )
    assert moved_ext == f"War.2.2025.{CLIP_ID}.mkv"
    assert clip_identity.extract_clip_id(moved_ext) == CLIP_ID

    literal = TemplateEngine.render(
        pattern="{movie:dot}.mkv",
        movie="War 2",
        ext=".mkv",
        clip_id=CLIP_ID,
    )
    assert literal == f"War.2.{CLIP_ID}.mkv"
    assert clip_identity.extract_clip_id(literal) == CLIP_ID


def test_clip_id_casing_modifier_never_uppercases_identity():
    rendered = TemplateEngine.render(
        pattern="{movie:dot}.{clip_id:upper}{ext}",
        movie="War 2",
        ext=".mkv",
        clip_id=CLIP_ID,
    )
    assert rendered == f"War.2.{CLIP_ID}.mkv"


def test_heroines_token_still_works_but_renders_empty_without_cast():
    rendered = TemplateEngine.render(
        pattern="{movie}.{heroines}.{scene}{ext}",
        movie="Movie",
        heroine_codes=[],
        scene_tag="Scene",
        ext=".mkv",
        clip_id=CLIP_ID,
    )
    assert rendered == f"Movie.Scene.{CLIP_ID}.mkv"

    with_cast = TemplateEngine.render(
        pattern="{movie}.{heroines}.{scene}{ext}",
        movie="Movie",
        heroine_codes=["HN7"],
        scene_tag="Scene",
        ext=".mkv",
        clip_id=CLIP_ID,
    )
    assert with_cast == f"Movie.HN7.Scene.{CLIP_ID}.mkv"


def test_existing_identity_is_parsed_out_of_the_movie_and_provenance(tmp_path):
    path = tmp_path / f"War.2.2024.2160p.NF.{CLIP_ID}.mkv"
    path.write_text("video")
    video = VideoFile(str(path))
    assert video.clip_id == CLIP_ID
    assert video.original_basename_no_ext == "War.2.2024.2160p.NF"
    assert CLIP_ID not in video.movie_name
    assert "2024" not in video.movie_name
    assert video.movie_name == "War 2 2160p NF"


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
        history_repo=HistoryRepository(
            AppDatabase(str(tmp_path / "test.db")),
            ClipRepository(AppDatabase(str(tmp_path / "test.db"))),
        ),
    )

    # Use Plex template with subfolder
    opts = RenameOptions(
        template_pattern="{movie:space} ({year})/{movie:space} - {scene:space}{ext}",
    )

    plan = engine.plan_batch([video], opts)
    assert len(plan.items) == 1
    clip_id = video.clip_id
    assert clip_identity.is_valid_clip_id(clip_id)
    expected_subpath = os.path.normpath(
        os.path.join(str(src_dir), "Interstellar (2014)", f"Interstellar - Docking.{clip_id}.mkv")
    )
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
