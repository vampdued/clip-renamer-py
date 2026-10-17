"""End-to-end checks that the application keeps its artefacts in the Data Directory
and projects Clip Records when a clip is resolved.
"""

import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from data_directory import DataDirectory


@pytest.fixture
def renamer_app(tmp_path):
    from rename_app import ClipRenamerApp

    window = ClipRenamerApp(data_dir=DataDirectory(tmp_path / "data"))
    yield window
    window.close()


# --- Step 1: everything lives in the Data Directory -------------------------


def test_no_durable_path_is_relative_to_the_working_directory(renamer_app):
    data_root = str(renamer_app.data_dir.root)
    for attribute in (
        "database_path",
        "tmdb_cache_path",
        "settings_path",
        "log_path",
        "history_file",
        "thumbnail_cache_dir",
    ):
        value = getattr(renamer_app, attribute)
        assert os.path.isabs(value), f"{attribute} is not absolute: {value}"
        assert os.path.normcase(value).startswith(os.path.normcase(data_root)), attribute


def test_the_database_and_thumbnail_directory_are_created(renamer_app):
    assert os.path.isdir(renamer_app.thumbnail_cache_dir)
    assert os.path.exists(renamer_app.database_path)


def test_clip_records_table_is_live_in_the_application_database(renamer_app):
    assert renamer_app.clip_repo.count() == 0
    assert renamer_app.clip_recorder is not None


def test_codebook_is_found_beside_the_application_when_not_yet_imported(renamer_app, tmp_path):
    # No Codebook in the fresh Data Directory: the app falls back to a legacy path
    # rather than throwing the sample data away.
    assert os.path.isabs(renamer_app.codebook_path)


def test_legacy_codebook_is_imported_when_the_data_directory_is_empty(tmp_path, monkeypatch):
    """A Codebook left beside the app must repopulate a fresh database on its own."""
    import json

    from data_directory import DataDirectory
    from rename_app import ClipRenamerApp

    legacy = tmp_path / "legacy"
    legacy.mkdir()
    (legacy / "heroine_codes.json").write_text(
        json.dumps({"Rashmika Mandanna": {"code": "HN26", "aliases": ["Rashmika"]}}),
        encoding="utf-8",
    )
    monkeypatch.chdir(legacy)

    window = ClipRenamerApp(data_dir=DataDirectory(tmp_path / "data"))
    try:
        assert window.actress_repo.count() >= 1
        assert "Rashmika Mandanna" in window.heroine_data
    finally:
        window.close()


def test_picking_an_actress_writes_the_codebook_into_the_data_directory(tmp_path, monkeypatch):
    """Choosing a TMDB person must save where the app's data lives, not in the cwd."""
    import json

    from data_directory import DataDirectory
    from rename_app import ClipRenamerApp

    working = tmp_path / "working"
    working.mkdir()
    monkeypatch.chdir(working)

    window = ClipRenamerApp(data_dir=DataDirectory(tmp_path / "data"))
    try:
        window._on_person_chosen({"name": "New Actress", "tmdb_id": 12345})

        assert "New Actress" in window.heroine_data
        target = os.path.normcase(os.path.abspath(window.codebook_path))
        assert target.startswith(os.path.normcase(str(DataDirectory(tmp_path / "data").root)))
        with open(window.codebook_path, encoding="utf-8") as fh:
            assert "New Actress" in json.load(fh)
        # Nothing may be left behind in the directory the app happened to start in.
        assert not (working / "heroine_codes.json").exists()
    finally:
        window.close()


def test_picking_an_alias_spelling_keeps_one_person_and_her_data(tmp_path, monkeypatch):
    """The alternate spelling of a merged pair updates the same actress.

    Picking 'Triptii Dimri' when the Codebook already holds 'Tripti Dimri'
    (both spellings on one entry) must not add a second key or row, must
    not trip the unique-TMDB-id constraint, and must keep her biography,
    photo, and favourite flag.
    """
    import json

    from data_directory import DataDirectory
    from rename_app import ClipRenamerApp

    working = tmp_path / "working"
    working.mkdir()
    monkeypatch.chdir(working)  # nothing for the legacy migrator to import

    window = ClipRenamerApp(data_dir=DataDirectory(tmp_path / "data"))
    try:
        window.heroine_data["Tripti Dimri"] = {
            "code": "HN16",
            "aliases": ["td", "Triptii Dimri"],
            "tmdb_id": 2100209,
        }
        window.actress_repo.apply_codebook_entry("Tripti Dimri", window.heroine_data["Tripti Dimri"])
        enriched = window.actress_repo.find_by_name("Tripti Dimri")
        enriched.biography = "Bio text"
        enriched.local_photo = str(tmp_path / "photo.jpg")
        enriched.is_favorite = True
        window.actress_repo.upsert(enriched)

        window._on_person_chosen(
            {
                "name": "Triptii Dimri",
                "tmdb_id": 2100209,
                "profile_path": "/x.jpg",
                "aliases": ["Triptii Dimri", "Tripti Dimri"],
            }
        )

        assert window.actress_repo.count() == 1  # no duplicate row
        row = window.actress_repo.find_by_name("Tripti Dimri")
        assert row.canonical_name == "Tripti Dimri"
        assert row.code == "TMDB2100209"  # the usual lazy upgrade
        assert row.profile_path == "/x.jpg"
        assert row.biography == "Bio text"  # restore data survived
        assert row.local_photo == str(tmp_path / "photo.jpg")
        assert row.is_favorite is True
        assert "Triptii Dimri" in row.aliases

        assert list(window.heroine_data) == ["Tripti Dimri"]  # one entry, canonical key
        with open(window.codebook_path, encoding="utf-8") as fh:
            saved = json.load(fh)
        assert list(saved) == ["Tripti Dimri"]
        assert saved["Tripti Dimri"]["code"] == "TMDB2100209"
    finally:
        window.close()


def test_the_actress_manager_is_pointed_at_the_window_codebook(renamer_app, monkeypatch):
    import rename_app as rename_app_module

    captured = {}

    class RecordingDialog:
        def __init__(self, heroine_data, parent=None, **kwargs):
            captured.update(kwargs)

        def exec(self):
            return 0

    monkeypatch.setattr(rename_app_module, "ManageActressesDialog", RecordingDialog)

    renamer_app.show_manage_actresses_dialog()

    assert captured["filename"] == renamer_app.codebook_path


# --- Backend tool state is resolved before it is trusted -------------------


def test_probing_waits_for_a_real_tool_check(renamer_app, monkeypatch, tmp_path):
    """Files added before the deferred detection timer must still be probed.

    Reading a not-yet-detected flag looks like "ffmpeg is missing", which once
    skipped probing and raised a false "Missing Tools" alert.
    """
    import rename_app as rename_app_module
    from media_utils import ToolAvailability

    monkeypatch.setattr(rename_app_module, "check_tools", lambda: ToolAvailability(ffmpeg=True, ffprobe=True))

    captured = {}
    monkeypatch.setattr(renamer_app.probe_queue, "enqueue_batch", lambda filepaths, **kwargs: captured.update(kwargs))

    clip = tmp_path / "clip.mp4"
    clip.write_text("video", encoding="utf-8")

    renamer_app._tools_detected = False  # the state a freshly opened window is in
    renamer_app.process_selected_files([str(clip)])

    assert captured["probe_enabled"] is True
    assert captured["thumb_enabled"] is True
    assert captured["tools"].ffprobe is True
    assert captured["tools"].ffmpeg is True


def test_the_missing_tools_alert_does_not_lock_the_user_out(renamer_app, monkeypatch):
    """Tools only drive probing: a missing binary must not disable selection or drag and drop."""
    import rename_app as rename_app_module

    shown = []

    class StubMessageBox:
        @staticmethod
        def warning(*args, **kwargs):
            shown.append(args)

    monkeypatch.setattr(rename_app_module, "QMessageBox", StubMessageBox)
    renamer_app._ffmpeg_missing_alerted = False
    renamer_app._ffprobe_missing_alerted = False

    renamer_app.handle_backend_tool_availability(True, True)

    assert shown, "the user must still be told the tools are missing"
    assert renamer_app.select_files_btn.isEnabled()
    assert renamer_app.acceptDrops()


def test_startup_tool_detection_warns_without_blocking(renamer_app, monkeypatch):
    """Startup detection must finish on a machine that has no ffmpeg (CI).

    The alert it raises is modal, and the event-loop flush after every test is
    what fires the deferred startup timer — so an unstubbed alert waited forever
    for a click and hung the whole run.
    """
    import rename_app as rename_app_module
    from media_utils import ToolAvailability

    shown = []

    class StubMessageBox:
        @staticmethod
        def warning(*args, **kwargs):
            shown.append(args)

    monkeypatch.setattr(rename_app_module, "check_tools", lambda: ToolAvailability(ffmpeg=False, ffprobe=False))
    monkeypatch.setattr(rename_app_module, "QMessageBox", StubMessageBox)

    renamer_app._tools_detected = False
    renamer_app.detect_backend_tools_once()

    assert shown, "a machine without the media tools must be told about it"
    assert renamer_app._tools_detected is True
    assert renamer_app._ffmpeg_missing_alerted is True
    assert renamer_app._ffprobe_missing_alerted is True


# --- Step 2: clips become durable records ----------------------------------


def test_applying_details_projects_a_clip_record(renamer_app, tmp_path):
    from rename_app import VideoFile

    clip_file = tmp_path / "incoming" / "Pushpa.2021.1080p.WEB-DL.mp4"
    clip_file.parent.mkdir(parents=True, exist_ok=True)
    clip_file.write_text("video", encoding="utf-8")

    video = VideoFile(str(clip_file))
    video.media_info = {"resolution": "1080p", "media_format": "SDR", "duration": "412"}

    renamer_app._record_clip(video, current_path=video.filepath)

    record = renamer_app.clip_repo.get(str(clip_file))
    assert record is not None
    assert record.filename == "Pushpa.2021.1080p.WEB-DL.mp4"
    assert record.resolution == "1080p"
    assert record.last_seen_at
    assert record.renamed_at is None


def test_recording_a_renamed_clip_keeps_source_and_destination(renamer_app, tmp_path):
    from rename_app import VideoFile

    source = tmp_path / "incoming" / "Old Name.mp4"
    source.parent.mkdir(parents=True, exist_ok=True)
    source.write_text("video", encoding="utf-8")
    destination = tmp_path / "library" / "Movie.2021.1080p.WEB-DL.HN26.Climax.mp4"
    destination.parent.mkdir(parents=True, exist_ok=True)

    video = VideoFile(str(source))
    video.movie_name = "Pushpa The Rise"
    video.year = "2021"
    video.heroines = ["Rashmika Mandanna"]
    video.scene_tag = "Climax"

    renamer_app._record_clip(video, current_path=str(destination), original_path=str(source), renamed=True)

    record = renamer_app.clip_repo.get(str(destination))
    assert record.movie_title == "Pushpa The Rise"
    assert record.year == "2021"
    assert record.original_path == str(source)
    assert record.scene_tag == "Climax"
    assert record.renamed_at is not None
    assert [member.name for member in record.cast] == ["Rashmika Mandanna"]


def test_recording_a_clip_without_a_cached_movie_claims_no_tmdb_identity(renamer_app, tmp_path):
    from rename_app import VideoFile

    clip_file = tmp_path / "clip.mp4"
    clip_file.write_text("video", encoding="utf-8")
    video = VideoFile(str(clip_file))
    video.movie_name = "A Title The Cache Has Never Seen"

    renamer_app._record_clip(video, current_path=video.filepath)

    assert renamer_app.clip_repo.get(str(clip_file)).tmdb_movie_id is None


def test_recording_never_raises_even_when_the_clip_is_broken(renamer_app):
    class Broken:
        @property
        def movie_name(self):
            raise RuntimeError("boom")

    # Must not propagate: a projection failure cannot be allowed to fail a rename.
    renamer_app._record_clip(Broken(), current_path="C:/nope.mp4")


def test_recorded_clip_survives_a_reresolution(renamer_app, tmp_path):
    from rename_app import VideoFile

    clip_file = tmp_path / "clip.mp4"
    clip_file.write_text("video", encoding="utf-8")
    video = VideoFile(str(clip_file))

    renamer_app._record_clip(video, current_path=str(clip_file), renamed=True)
    first = renamer_app.clip_repo.get(str(clip_file))

    video.movie_name = "Corrected"
    renamer_app._record_clip(video, current_path=str(clip_file))
    second = renamer_app.clip_repo.get(str(clip_file))

    assert renamer_app.clip_repo.count() == 1
    assert second.movie_title == "Corrected"
    assert second.renamed_at == first.renamed_at
