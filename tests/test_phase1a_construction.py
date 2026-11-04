"""Phase 1a (unified-plane design): GUI plane construction consolidation.

The window must build its control plane from its own handles exclusively
(F-057), through one path, stamping actor "user" and the window's instance
id. This pins the single construction path that every later migrated
surface (codebook, clip-edit, templates, rename) builds on.
"""

import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from data_directory import DataDirectory


@pytest.fixture
def window(tmp_path):
    from rename_app import ClipRenamerApp

    w = ClipRenamerApp(data_dir=DataDirectory(tmp_path / "data"))
    yield w
    w.close()


def test_build_plane_reuses_window_handles(window):
    """_build_plane wraps the window's live handles, never second ones."""
    plane = window._build_plane()
    assert plane.db is window.db
    assert plane.actress_repo is window.actress_repo
    assert plane.clip_repo is window.clip_repo
    assert plane.history_repo is window.history_repo
    assert plane.activity_repo is window.activity_repo
    assert plane.tmdb_client is window.tmdb_client
    assert plane.engine is window.rename_engine
    assert plane.data_dir is window.data_dir


def test_build_plane_stamps_user_actor_and_window_instance_id(window):
    """GUI paths stamp actor "user" and the registered instance id."""
    window.gui_instance_id = "test-instance-1"
    plane = window._build_plane()
    assert plane.actor == "user"
    assert plane.instance_id == "test-instance-1"


def test_build_plane_instance_id_follows_registration(window):
    """The plane is built on demand, so a late registration is stamped."""
    assert window.gui_instance_id is None
    assert window._build_plane().instance_id is None
    window.gui_instance_id = "registered-later"
    assert window._build_plane().instance_id == "registered-later"
