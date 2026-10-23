"""GUI library setting (#23): indicator, auto-publish hook, failure visibility.

Headless Qt (offscreen): the Settings entry shows connected / not configured,
a successful rename auto-publishes when configured, and a publish failure
lands in the activity feed without touching the rename.
"""

import pytest

import clip_identity
import library_publisher
from data_directory import DataDirectory
from database.clip_repo import ClipRecordModel
from rename_app import ClipRenamerApp


@pytest.fixture
def gui_app(tmp_path):
    app = ClipRenamerApp(data_dir=DataDirectory(tmp_path / "data"))
    yield app
    app.close()


def test_indicator_shows_not_configured_by_default(gui_app):
    assert gui_app.library_catalogue_action.text() == "Library Catalogue: Not configured"
    assert gui_app.clear_library_catalogue_action.isEnabled() is False


def test_indicator_shows_connected_and_clear_disables(gui_app, tmp_path):
    lib = str(tmp_path / "catalogue.sqlite")
    gui_app.library_catalogue_path = lib
    gui_app._update_library_indicator()

    assert gui_app.library_catalogue_action.text() == "Library Catalogue: Connected (catalogue.sqlite)"
    assert gui_app.clear_library_catalogue_action.isEnabled() is True

    gui_app.clear_library_catalogue()
    assert gui_app.library_catalogue_path is None
    assert gui_app.library_catalogue_action.text() == "Library Catalogue: Not configured"
    assert gui_app.clear_library_catalogue_action.isEnabled() is False


def test_auto_publish_failure_is_visible_in_activity(gui_app, tmp_path):
    clip_path = str(tmp_path / "clip.mp4")
    record = gui_app.clip_repo.upsert(ClipRecordModel(path=clip_path))
    bad_lib = str(tmp_path / "not-a-database.sqlite")
    with open(bad_lib, "w") as fh:
        fh.write("not sqlite")
    gui_app.library_catalogue_path = bad_lib

    seen = []
    gui_app._record_user_activity = lambda operation, summary, affected=None: seen.append(
        (operation, summary, affected)
    )

    gui_app._auto_publish_after_rename(clip_path)  # must not raise

    assert len(seen) == 1
    operation, summary, affected = seen[0]
    assert operation == "library.publish.failed"
    assert affected["clip_id"] == record.clip_id
    assert affected["path"] == clip_path
    assert affected["error"]


def test_auto_publish_conflict_is_visible_in_activity(gui_app, tmp_path, monkeypatch):
    clip_path = str(tmp_path / "clip.mp4")
    record = gui_app.clip_repo.upsert(ClipRecordModel(path=clip_path))
    gui_app.library_catalogue_path = str(tmp_path / "catalogue.sqlite")
    other_id = clip_identity.mint_clip_id()
    conflict = library_publisher.PublishResult(
        clip_id=record.clip_id or "",
        published=False,
        reason="conflict",
        scene_id=7,
        conflict_clip_id=other_id,
        file_missing=False,
    )
    monkeypatch.setattr(library_publisher, "auto_publish_record", lambda *args, **kwargs: conflict)

    seen = []
    gui_app._record_user_activity = lambda operation, summary, affected=None: seen.append(
        (operation, summary, affected)
    )

    gui_app._auto_publish_after_rename(clip_path)  # must not raise

    assert len(seen) == 1
    operation, summary, affected = seen[0]
    assert operation == "library.publish.conflict"
    assert "different Clip ID" in summary
    assert affected == {"clip_id": record.clip_id, "path": clip_path, "conflict_clip_id": other_id}


def test_auto_publish_skipped_when_not_configured(gui_app, tmp_path):
    clip_path = str(tmp_path / "clip.mp4")
    gui_app.clip_repo.upsert(ClipRecordModel(path=clip_path))
    gui_app.library_catalogue_path = None

    seen = []
    gui_app._record_user_activity = lambda operation, summary, affected=None: seen.append(operation)

    gui_app._auto_publish_after_rename(clip_path)  # must not raise

    assert seen == []
