"""Clip identity through planning, execution, and undo/re-apply (#14-#18).

The durable Clip Record is the contract under test: a Clip ID is minted once,
serialized verbatim into the plan, and follows the file through rename,
collision handling, undo, and re-apply without ever duplicating a row.
"""

import copy
import os

import pytest

import clip_identity
from control_plane import ACTOR_MCP, build_control_plane, op_execute, op_plan, plan_from_dict
from control_plane import ControlPlaneError
from database.clip_repo import CastMember, ClipRecordModel, ClipRepository
from database.connection import AppDatabase
from database.history_repo import HistoryRepository
from rename_engine import RenameEngine, RenameOptions, VideoFile


CANONICAL = "{movie:dot}.{year}.{resolution}.{source}.{clip_id}{ext}"


def make_plane(tmp_path):
    data = tmp_path / "data"
    data.mkdir()
    return build_control_plane(data_dir=str(data), actor=ACTOR_MCP)


def make_clip(tmp_path):
    path = tmp_path / "Show.S01E01.1080p.mp4"
    path.write_bytes(b"\x00" * 64)
    return path


def make_video(tmp_path, clip_id, name="Clip.mkv"):
    path = tmp_path / name
    path.write_text("video")
    video = VideoFile(str(path))
    video.clip_id = clip_id
    video.movie_name = "My Movie"
    video.year = "2024"
    video.source = "SRC"
    video.media_info = {"resolution": "1080p"}
    return video


# ---------------------------------------------------------------- #14 Plan JSON ---


def test_plan_json_carries_the_clip_id_verbatim(tmp_path):
    plane = make_plane(tmp_path)
    try:
        src = make_clip(tmp_path)
        payload = op_plan(plane, [str(src)], movie="Test Movie", year="2022")
        item = payload["items"][0]
        clip_id = item["clip_id"]

        assert clip_identity.is_valid_clip_id(clip_id)
        assert clip_identity.extract_clip_id(item["dst"]) == clip_id

        restored, _ = plan_from_dict(payload)
        assert restored.items[0].video.clip_id == clip_id
    finally:
        plane.db.close()


def test_plan_without_a_clip_id_is_rejected_with_re_plan_guidance(tmp_path):
    plane = make_plane(tmp_path)
    try:
        src = make_clip(tmp_path)
        payload = op_plan(plane, [str(src)], movie="Test Movie", year="2022")

        missing = copy.deepcopy(payload)
        del missing["items"][0]["clip_id"]
        with pytest.raises(ControlPlaneError, match="Re-plan"):
            plan_from_dict(missing)

        malformed = copy.deepcopy(payload)
        malformed["items"][0]["clip_id"] = "not-a-clip-id"
        with pytest.raises(ControlPlaneError, match="Invalid Clip ID"):
            plan_from_dict(malformed)

        mismatched = copy.deepcopy(payload)
        mismatched["items"][0]["clip_id"] = "cr_bbbbbbbbbb"
        with pytest.raises(ControlPlaneError, match="Re-plan"):
            plan_from_dict(mismatched)
    finally:
        plane.db.close()


# ---------------------------------------------------------------- #15 Rekey ---


def test_execute_rekeys_the_existing_record_in_place(tmp_path):
    plane = make_plane(tmp_path)
    try:
        src = make_clip(tmp_path)
        original = plane.clip_repo.upsert(
            ClipRecordModel(
                path=str(src),
                movie_title="Old Title",
                year="1999",
                tmdb_movie_id=603,
                media_type="movie",
                original_path="/library/original.mp4",
                cast=[CastMember(code="HN7", name="Jane Doe", tmdb_person_id=7)],
                size_bytes=11,
                mtime=22,
            )
        )
        clip_id = original.clip_id
        assert clip_identity.is_valid_clip_id(clip_id)

        payload = op_plan(plane, [str(src)], movie="Test Movie", year="2022")
        assert payload["items"][0]["clip_id"] == clip_id

        result = op_execute(plane, payload, confirmed=True)
        dst = result["operations"][0]["dst"]

        assert result["renamed"] == 1
        assert result["operations"][0]["clip_id"] == clip_id
        assert plane.clip_repo.get_by_path(str(src)) is None
        assert plane.clip_repo.count() == 1

        record = plane.clip_repo.get_by_path(dst)
        assert record.clip_id == clip_id
        assert record.cast[0].code == "HN7"
        assert record.tmdb_movie_id == 603
        assert record.media_type == "movie"
        assert record.original_path == "/library/original.mp4"

        batch = plane.history_repo.get_batch(result["batch_id"])
        assert [item.clip_id for item in batch.items] == [clip_id]
    finally:
        plane.db.close()


def test_execute_creates_a_minimal_record_when_none_exists(tmp_path):
    plane = make_plane(tmp_path)
    try:
        src = make_clip(tmp_path)
        assert plane.clip_repo.count() == 0

        payload = op_plan(plane, [str(src)], movie="Test Movie", year="2022")
        clip_id = payload["items"][0]["clip_id"]
        result = op_execute(plane, payload, confirmed=True)
        dst = result["operations"][0]["dst"]

        assert result["operations"][0]["clip_id"] == clip_id
        record = plane.clip_repo.get_by_path(dst)
        assert record is not None
        assert record.clip_id == clip_id
        assert record.movie_title == "Test Movie"
        assert plane.clip_repo.count() == 1
    finally:
        plane.db.close()


# ---------------------------------------------------------------- #16 Edge Cases ---


def _engine_with_clip_repo(tmp_path):
    db = AppDatabase(str(tmp_path / "identity.db"))
    clip_repo = ClipRepository(db)
    return RenameEngine(clip_repo=clip_repo), clip_repo, db


def test_collision_suffix_stays_before_the_identity(tmp_path):
    clip_id = "cr_aaaaaaaaaa"
    video = make_video(tmp_path, clip_id)
    engine = RenameEngine()
    options = RenameOptions(collision_strategy="suffix", template_pattern=CANONICAL)

    plan = engine.plan_batch([video], options)
    target = plan.items[0].dst_path
    open(target, "w").close()

    result = engine.execute_plan(plan, options)

    expected = tmp_path / f"My.Movie.2024.1080p.SRC (1).{clip_id}.mkv"
    assert result.renamed == 1
    assert video.filepath == str(expected)
    assert clip_identity.extract_clip_id(video.filename) == clip_id


def test_truncation_reserves_the_identity_and_extension(tmp_path):
    clip_id = "cr_aaaaaaaaaa"
    video = make_video(tmp_path, clip_id)
    video.movie_name = "A Very Long Movie Title " * 12
    engine = RenameEngine()
    max_len = len(str(tmp_path)) + 80
    options = RenameOptions(
        collision_strategy="skip",
        template_pattern=CANONICAL,
        max_path_len=max_len,
    )

    plan = engine.plan_batch([video], options)
    assert len(plan.items[0].dst_path) > max_len

    result = engine.execute_plan(plan, options)

    assert result.renamed == 1
    assert result.safety_adjustments == 1
    assert len(video.filepath) <= max_len
    assert clip_identity.extract_clip_id(video.filename) == clip_id
    assert video.filepath.endswith(f".{clip_id}.mkv")


def test_truncation_skips_when_the_identity_cannot_fit(tmp_path):
    clip_id = "cr_aaaaaaaaaa"
    video = make_video(tmp_path, clip_id)
    video.movie_name = "A Very Long Movie Title " * 12
    engine = RenameEngine()
    max_len = len(str(tmp_path)) + 10
    options = RenameOptions(
        collision_strategy="skip",
        template_pattern=CANONICAL,
        max_path_len=max_len,
    )

    plan = engine.plan_batch([video], options)
    result = engine.execute_plan(plan, options)

    assert result.renamed == 0
    assert result.skipped == 1
    assert result.path_too_long_skips == 1
    assert result.operations[0]["status"] == "skipped"
    assert "cannot fit" in result.operations[0]["reason"]
    assert os.path.exists(str(tmp_path / "Clip.mkv"))


def test_overwriting_the_same_identity_is_allowed(tmp_path):
    clip_id = "cr_aaaaaaaaaa"
    video = make_video(tmp_path, clip_id)
    engine = RenameEngine()
    options = RenameOptions(collision_strategy="overwrite", template_pattern=CANONICAL)

    plan = engine.plan_batch([video], options)
    target = plan.items[0].dst_path
    with open(target, "w") as handle:
        handle.write("old copy")

    result = engine.execute_plan(plan, options)

    assert result.renamed == 1
    assert video.filepath == target
    with open(target) as handle:
        assert handle.read() == "video"


def test_overwriting_a_different_identity_requires_explicit_force(tmp_path):
    source_id = "cr_aaaaaaaaaa"
    destination_id = "cr_bbbbbbbbbb"
    video = make_video(tmp_path, source_id)
    engine, clip_repo, db = _engine_with_clip_repo(tmp_path)
    try:
        options = RenameOptions(collision_strategy="overwrite", template_pattern=CANONICAL)
        plan = engine.plan_batch([video], options)
        target = plan.items[0].dst_path
        with open(target, "w") as handle:
            handle.write("belongs to the other clip")
        clip_repo.upsert(ClipRecordModel(path=target, clip_id=destination_id))

        refused = engine.execute_plan(plan, options)

        assert refused.renamed == 0
        assert refused.skipped == 1
        reason = refused.operations[0]["reason"]
        assert destination_id in reason and source_id in reason
        assert "without force" in reason
        with open(target) as handle:
            assert handle.read() == "belongs to the other clip"

        options.force_overwrite_different_clip = True
        forced = engine.execute_plan(plan, options)

        assert forced.renamed == 1
        assert forced.operations[0]["clip_id"] == source_id
        assert video.filepath == target
        assert clip_repo.get_by_path(target).clip_id == source_id
        assert clip_repo.count() == 1
    finally:
        db.close()


# ---------------------------------------------------------------- #17 Undo / Re-apply ---


def _engine_with_history(tmp_path):
    db = AppDatabase(str(tmp_path / "history.db"))
    clip_repo = ClipRepository(db)
    history_repo = HistoryRepository(db, clip_repo=clip_repo)
    return RenameEngine(history_repo=history_repo, clip_repo=clip_repo), clip_repo, history_repo, db


def _record_clip(clip_repo, path, clip_id):
    return clip_repo.upsert(
        ClipRecordModel(
            path=str(path),
            clip_id=clip_id,
            original_path="/library/original.mp4",
            movie_title="Original Title",
            year="1999",
            tmdb_movie_id=603,
            media_type="movie",
            cast=[CastMember(code="HN7", name="Jane Doe", tmdb_person_id=7)],
        )
    )


def test_undo_and_reapply_carry_identity_and_metadata_both_ways(tmp_path):
    clip_id = "cr_aaaaaaaaaa"
    video = make_video(tmp_path, clip_id)
    engine, clip_repo, history_repo, db = _engine_with_history(tmp_path)
    try:
        _record_clip(clip_repo, video.filepath, clip_id)
        options = RenameOptions(template_pattern=CANONICAL)
        result = engine.execute_plan(engine.plan_batch([video], options), options)
        batch_id = result.batch_id
        renamed_path = video.filepath
        stats = (clip_repo.get_by_path(renamed_path).size_bytes, clip_repo.get_by_path(renamed_path).mtime)

        undo = engine.undo_batch(batch_id)

        assert undo.success_count == 1 and undo.issues == []
        record = clip_repo.get_by_path(str(tmp_path / "Clip.mkv"))
        assert record is not None and record.clip_id == clip_id
        assert record.cast[0].code == "HN7"
        assert record.tmdb_movie_id == 603
        assert record.original_path == "/library/original.mp4"
        assert (record.size_bytes, record.mtime) == stats
        assert clip_repo.get_by_path(renamed_path) is None
        assert clip_repo.count() == 1

        reapplied = engine.reapply_batch(batch_id)

        assert reapplied.success_count == 1 and reapplied.issues == []
        record = clip_repo.get_by_path(renamed_path)
        assert record.clip_id == clip_id
        assert record.cast[0].code == "HN7"
        assert record.tmdb_movie_id == 603
        assert record.original_path == "/library/original.mp4"
        assert (record.size_bytes, record.mtime) == stats
        assert clip_repo.get_by_path(str(tmp_path / "Clip.mkv")) is None
        assert clip_repo.count() == 1
    finally:
        db.close()


def test_partial_undo_and_reapply_leave_each_identity_at_its_file(tmp_path):
    engine, clip_repo, history_repo, db = _engine_with_history(tmp_path)
    try:
        first = make_video(tmp_path, "cr_aaaaaaaaaa", "First.mkv")
        second = make_video(tmp_path, "cr_bbbbbbbbbb", "Second.mkv")
        _record_clip(clip_repo, first.filepath, "cr_aaaaaaaaaa")
        _record_clip(clip_repo, second.filepath, "cr_bbbbbbbbbb")
        options = RenameOptions(template_pattern=CANONICAL)
        result = engine.execute_plan(engine.plan_batch([first, second], options), options)
        first_src = str(tmp_path / "First.mkv")
        second_src = str(tmp_path / "Second.mkv")
        first_dst, second_dst = first.filepath, second.filepath

        # Block the first item's original path, so the undo is partial.
        open(first_src, "w").close()
        undo = engine.undo_batch(result.batch_id)

        assert undo.success_count == 1
        assert len(undo.issues) == 1
        assert clip_repo.get_by_path(first_dst).clip_id == "cr_aaaaaaaaaa"
        assert clip_repo.get_by_path(second_src).clip_id == "cr_bbbbbbbbbb"
        assert clip_repo.get_by_path(second_dst) is None

        os.remove(first_src)
        reapplied = engine.reapply_batch(result.batch_id)

        assert reapplied.success_count == 1
        assert clip_repo.get_by_path(second_dst).clip_id == "cr_bbbbbbbbbb"
        assert clip_repo.get_by_path(second_src) is None
        assert clip_repo.get_by_path(first_dst).clip_id == "cr_aaaaaaaaaa"
    finally:
        db.close()


def test_a_different_identity_blocks_undo_instead_of_merging(tmp_path):
    clip_id = "cr_aaaaaaaaaa"
    video = make_video(tmp_path, clip_id)
    engine, clip_repo, history_repo, db = _engine_with_history(tmp_path)
    try:
        _record_clip(clip_repo, video.filepath, clip_id)
        options = RenameOptions(template_pattern=CANONICAL)
        result = engine.execute_plan(engine.plan_batch([video], options), options)
        renamed_path = video.filepath
        original_path = str(tmp_path / "Clip.mkv")

        clip_repo.upsert(ClipRecordModel(path=original_path, clip_id="cr_bbbbbbbbbb"))
        undo = engine.undo_batch(result.batch_id)

        assert undo.success_count == 0
        assert any("cr_bbbbbbbbbb" in issue for issue in undo.issues)
        assert os.path.exists(renamed_path)
        assert clip_repo.get_by_path(renamed_path).clip_id == clip_id
        assert clip_repo.get_by_path(original_path).clip_id == "cr_bbbbbbbbbb"
    finally:
        db.close()


def test_a_different_identity_blocks_reapply_instead_of_merging(tmp_path):
    clip_id = "cr_aaaaaaaaaa"
    video = make_video(tmp_path, clip_id)
    engine, clip_repo, history_repo, db = _engine_with_history(tmp_path)
    try:
        _record_clip(clip_repo, video.filepath, clip_id)
        options = RenameOptions(template_pattern=CANONICAL)
        result = engine.execute_plan(engine.plan_batch([video], options), options)
        renamed_path = video.filepath
        original_path = str(tmp_path / "Clip.mkv")
        assert engine.undo_batch(result.batch_id).success_count == 1

        clip_repo.upsert(ClipRecordModel(path=renamed_path, clip_id="cr_bbbbbbbbbb"))
        reapplied = engine.reapply_batch(result.batch_id)

        assert reapplied.success_count == 0
        assert any("cr_bbbbbbbbbb" in issue for issue in reapplied.issues)
        assert os.path.exists(original_path)
        assert clip_repo.get_by_path(original_path).clip_id == clip_id
        assert clip_repo.get_by_path(renamed_path).clip_id == "cr_bbbbbbbbbb"
    finally:
        db.close()


# ---------------------------------------------------------------- #18 History ---


def test_history_details_show_each_items_clip_id():
    from ui.dialogs.history_dialog import RenameHistoryDialog

    class Dummy:
        _counts = staticmethod(RenameHistoryDialog._counts)

    entry = {
        "timestamp": "2026-01-01T00:00:00",
        "renames": [
            {
                "src": "/movies/rough.mkv",
                "dst": "/movies/Movie.2024.cr_7k3m2q9xrt.mkv",
                "clip_id": "cr_7k3m2q9xrt",
            }
        ],
    }
    html = RenameHistoryDialog._batch_details_html(Dummy(), entry)
    assert "cr_7k3m2q9xrt" in html


def test_execute_refuses_a_plan_id_that_disagrees_with_the_source_record(tmp_path):
    """The durable owner wins over a filename token; no file moves."""
    filename_id = "cr_aaaaaaaaaa"
    record_id = "cr_bbbbbbbbbb"
    video = make_video(tmp_path, filename_id)
    engine, clip_repo, db = _engine_with_clip_repo(tmp_path)
    try:
        clip_repo.upsert(ClipRecordModel(path=video.filepath, clip_id=record_id))
        options = RenameOptions(template_pattern=CANONICAL)
        plan = engine.plan_batch([video], options)

        result = engine.execute_plan(plan, options)

        assert result.renamed == 0
        assert result.skipped == 1
        assert record_id in result.operations[0]["reason"]
        assert os.path.exists(str(tmp_path / "Clip.mkv"))
        assert clip_repo.get_by_path(str(tmp_path / "Clip.mkv")).clip_id == record_id
    finally:
        db.close()


def test_recreated_records_keep_the_original_path_as_provenance(tmp_path):
    clip_id = "cr_aaaaaaaaaa"
    video = make_video(tmp_path, clip_id)
    engine, clip_repo, history_repo, db = _engine_with_history(tmp_path)
    try:
        options = RenameOptions(template_pattern=CANONICAL)
        result = engine.execute_plan(engine.plan_batch([video], options), options)
        renamed_path = video.filepath
        original_path = str(tmp_path / "Clip.mkv")

        # Simulate a pruned record before undo.
        clip_repo.delete(renamed_path)
        assert engine.undo_batch(result.batch_id).success_count == 1
        recreated = clip_repo.get_by_path(original_path)
        assert recreated.clip_id == clip_id
        assert recreated.original_path == original_path

        # ...and again before re-apply.
        clip_repo.delete(original_path)
        assert engine.reapply_batch(result.batch_id).success_count == 1
        recreated = clip_repo.get_by_path(renamed_path)
        assert recreated.clip_id == clip_id
        assert recreated.original_path == original_path
    finally:
        db.close()
