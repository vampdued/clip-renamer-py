"""Phase 1 gate (unified-plane design, item 15): migration shadow harness.

Each case runs the SAME operation twice, on two identically seeded,
isolated data directories:

* the legacy leg — the pre-Phase-1 direct write (repository ``update_checked``
  or the settings writer), exactly what the GUI used to do;
* the plane leg — the migrated ``op_*`` call the GUI now routes through.

The legs never share a store, so a write is never applied twice to the
same rows. Equality means the same store state on the tables the operation
touches, excluding timestamps (``updated_at``/``created_at``) and excluding
activity rows that differ only by actor tag by design (G3).

One deliberate, documented delta is NOT a failure: the legacy legs emit no
data-edit row and no activity row (that invisibility is why dialog-saved
changes never reached a second GUI), while the plane leg emits both. The
tests assert the business payloads are equal AND that the plane leg gained
exactly that observability — payload parity plus the intended improvement.

Destructive operations are never executed twice: rename is covered by plan
comparison only (``test_shadow_rename_plan_comparison_without_execution``) —
both engines plan the same files, neither plan is executed, and the test
asserts no file moved and no destination appeared.
"""

import json
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from control_plane import (
    build_control_plane,
    op_clip_edit,
    op_codebook_edit,
    op_codebook_lookup,
    op_template_add,
)
from database.actress_repo import ActressModel
from database.clip_repo import CastMember, ClipRecordModel
from rename_app import VideoFile
from rename_engine import RenameOptions
from settings_store import SettingsStore

FIXED_CLIP_ID = "cr_0123456789"


@pytest.fixture
def pair(tmp_path):
    """Two identically seeded planes on isolated data dirs.

    Returns ``(legacy, plane, paths)`` where ``paths`` maps each leg to its
    clip-record path (the paths differ by directory by construction, so
    snapshots compare business fields, never the path itself).
    """
    legs = {}
    for name in ("legacy", "plane"):
        data = tmp_path / f"{name}-data"
        cp = build_control_plane(data_dir=str(data))
        clip_path = str(tmp_path / f"{name}-clips" / "a.mkv")
        cp.actress_repo.upsert(
            ActressModel(
                canonical_name="Asha",
                code="HN1",
                biography="Bio kept",
                tags=["old"],
                profile_path="/t/old.jpg",
            )
        )
        cp.clip_repo.upsert(
            ClipRecordModel(
                path=clip_path,
                filename="A.mkv",
                movie_title="Stored Title",
                year="2019",
                scene_tag="Scene",
                source="WEB-DL",
                cast=[CastMember(code="HN587", name="Pooja Hegde", tmdb_person_id=587753)],
            )
        )
        legs[name] = cp
    yield (
        legs["legacy"],
        legs["plane"],
        {
            "legacy": str(tmp_path / "legacy-clips" / "a.mkv"),
            "plane": str(tmp_path / "plane-clips" / "a.mkv"),
        },
    )
    for cp in legs.values():
        cp.db.close()


def _clip_business(record):
    return {
        "movie_title": record.movie_title,
        "year": record.year,
        "scene_tag": record.scene_tag,
        "source": record.source,
        "cast": [(m.code, m.name) for m in record.cast],
        "tmdb_movie_id": record.tmdb_movie_id,
        "media_type": record.media_type,
        "content_type": record.content_type,
    }


def _codebook_business(model):
    return {
        "canonical_name": model.canonical_name,
        "code": model.code,
        "aliases": sorted(model.aliases),
        "tmdb_id": model.tmdb_id,
        "profile_path": model.profile_path,
        "tags": sorted(model.tags),
        "is_favorite": model.is_favorite,
        "biography": model.biography,
    }


def _presets(cp):
    # Fresh store per read: the plane writes the settings file directly,
    # so a cached store would report the pre-write presets.
    return dict(SettingsStore(cp.settings_path).load().custom_naming_presets)


def _observability(cp, operation):
    """(data-edit rows, activity rows) for one operation on one leg."""
    edits = [e for e in cp.history_repo.list_data_edits() if e.operation == operation]
    events = [e for e in cp.activity_repo.since(0) if e.operation == operation]
    return edits, events


def test_shadow_clip_edit_matches_legacy_repo_write(pair):
    """Clip edit: plane op == direct ``update_checked`` on business fields."""
    legacy, plane, paths = pair
    legacy_before = legacy.clip_repo.get_by_path(paths["legacy"])
    plane_before = plane.clip_repo.get_by_path(paths["plane"])

    legacy.clip_repo.update_checked(
        paths["legacy"],
        legacy_before.revision,
        {"movie_title": "New Title", "year": "2020", "scene_tag": "NewScene"},
    )
    op_clip_edit(
        plane,
        src=paths["plane"],
        expected_revision=plane_before.revision,
        fields={"title": "New Title", "year": "2020", "scene": "NewScene"},
        confirmed=True,
    )

    legacy_after = legacy.clip_repo.get_by_path(paths["legacy"])
    plane_after = plane.clip_repo.get_by_path(paths["plane"])
    assert _clip_business(legacy_after) == _clip_business(plane_after)
    assert legacy_after.revision == legacy_before.revision + 1
    assert plane_after.revision == plane_before.revision + 1
    # The cast the edit never touched survives identically on both legs.
    assert _clip_business(plane_after)["cast"] == [("HN587", "Pooja Hegde")]

    legacy_edits, legacy_events = _observability(legacy, "clip.edit")
    plane_edits, plane_events = _observability(plane, "clip.edit")
    assert (legacy_edits, legacy_events) == ([], [])
    assert len(plane_edits) == 1 and len(plane_events) == 1
    assert plane_edits[0].inverse["fields"]["title"] == "Stored Title"


def test_shadow_codebook_edit_matches_legacy_repo_write(pair):
    """Codebook edit: plane op == direct ``update_checked``, bio preserved."""
    legacy, plane, _paths = pair
    legacy_before = legacy.actress_repo.get_by_name("Asha")
    plane_entry = op_codebook_lookup(plane, "Asha")["entries"][0]

    legacy.actress_repo.update_checked(
        legacy_before.id,
        legacy_before.revision,
        {"tags_json": json.dumps(["new"]), "is_favorite": 1, "profile_path": "/t/p.jpg"},
    )
    op_codebook_edit(
        plane,
        entry_id=plane_entry["id"],
        expected_revision=plane_entry["revision"],
        fields={"tags": ["new"], "is_favorite": True, "profile_path": "/t/p.jpg"},
        confirmed=True,
    )

    legacy_after = legacy.actress_repo.get_by_name("Asha")
    plane_after = plane.actress_repo.get_by_name("Asha")
    assert _codebook_business(legacy_after) == _codebook_business(plane_after)
    assert legacy_after.revision == legacy_before.revision + 1
    assert plane_after.revision == plane_entry["revision"] + 1
    assert plane_after.biography == "Bio kept"  # outside the edit, never clobbered

    legacy_edits, legacy_events = _observability(legacy, "codebook.edit")
    plane_edits, plane_events = _observability(plane, "codebook.edit")
    assert (legacy_edits, legacy_events) == ([], [])
    assert len(plane_edits) == 1 and len(plane_events) == 1


def test_shadow_template_add_matches_legacy_settings_write(pair):
    """Template add: plane op == direct settings-store write."""
    legacy, plane, _paths = pair
    assert _presets(legacy) == _presets(plane) == {}

    SettingsStore(legacy.settings_path).update(custom_naming_presets={"Shadow Preset": "{title}"})
    op_template_add(plane, name="Shadow Preset", pattern="{title}", confirmed=True)

    assert _presets(legacy) == _presets(plane) == {"Shadow Preset": "{title}"}

    legacy_edits, legacy_events = _observability(legacy, "template.add")
    plane_edits, plane_events = _observability(plane, "template.add")
    assert (legacy_edits, legacy_events) == ([], [])
    assert len(plane_edits) == 1 and len(plane_events) == 1
    assert plane_edits[0].inverse == {"name": "Shadow Preset"}


def test_shadow_codebook_lookup_matches_repo_read(pair):
    """Read shape: plane lookup returns the repo read, same entries."""
    legacy, plane, _paths = pair
    legacy_models = legacy.actress_repo.search_prefix("Ash", limit=20)
    legacy_names = {m.canonical_name: _codebook_business(m) for m in legacy_models}
    exact = legacy.actress_repo.get_by_name("Asha")
    assert exact is not None
    legacy_names[exact.canonical_name] = _codebook_business(exact)

    result = op_codebook_lookup(plane, "Ash")
    plane_names = {e["canonical_name"]: e for e in result["entries"]}

    assert set(plane_names) == set(legacy_names)
    for name, business in legacy_names.items():
        entry = plane_names[name]
        for key, value in business.items():
            assert entry[key] == value, (name, key)
    # Revision tokens agree too: both legs seeded identically, nothing edited.
    assert plane_names["Asha"]["revision"] == exact.revision


def test_shadow_rename_plan_comparison_without_execution(tmp_path):
    """Rename: plan comparison only — neither plan is ever executed.

    Two engines plan identical files (same names, same metadata, same fixed
    Clip ID) on separate directories. The proposed destinations must match
    exactly, and afterwards every source must still be in place and no
    destination file may exist: no rename was applied, once or twice.
    """
    plans = []
    for name in ("legacy", "plane"):
        media = tmp_path / f"{name}-media"
        media.mkdir()
        src = media / "rough cut.mp4"
        src.write_text("video")
        cp = build_control_plane(data_dir=str(tmp_path / f"{name}-data"))
        try:
            video = VideoFile(str(src))
            video.movie_name = "My Movie"
            video.year = "2020"
            video.source = "WEB-DL"
            video.heroines = []
            video.media_info = {"resolution": "1080p"}
            video.clip_id = FIXED_CLIP_ID
            plans.append((src, cp.engine.plan_batch([video], RenameOptions())))
        finally:
            cp.db.close()

    shapes = [[(item.original_name, item.proposed_name, item.status) for item in plan.items] for _src, plan in plans]
    assert shapes[0] == shapes[1]
    assert len(shapes[0]) == 1
    assert shapes[0][0][2].startswith("will-rename")

    for src, plan in plans:
        assert src.exists()  # nothing moved
        assert not os.path.exists(plan.items[0].dst_path)  # nothing created
