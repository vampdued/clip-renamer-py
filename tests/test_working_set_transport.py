"""tests/test_working_set_transport.py — Integration tests for Stage 3 working-set socket transport."""

import os
import sys
from typing import Any, Dict, List, Optional

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from snapshot_transport import (
    LOOPBACK_HOST,
    SnapshotError,
    SnapshotServer,
    fetch_working_set_list,
    send_working_set_update,
)


def test_working_set_list_success():
    """fetch_working_set_list returns the working set dictionary from SnapshotServer."""
    dummy_payload = {
        "instance_id": "test-inst",
        "project_path": "C:/test/proj.crproj",
        "is_dirty": False,
        "total_count": 1,
        "clips": [
            {
                "row_index": 0,
                "path": "C:/videos/test.mp4",
                "clip_id": "cr_1234567890",
                "movie": "Test Movie",
                "year": "2023",
                "heroines": ["Heroine A"],
                "source": "WEB-DL",
                "format": "AVC",
                "resolution": "1080p",
                "scene": "Opening",
                "proposed_name": "Test.Movie.2023.1080p.WEB-DL.AVC.HA0.cr_1234567890.mp4",
            }
        ],
    }

    server = SnapshotServer(
        get_snapshot=lambda: {},
        get_working_set=lambda paths: dummy_payload,
    )
    server.start()
    try:
        res = fetch_working_set_list(LOOPBACK_HOST, server.port, server.token)
        assert res == dummy_payload
    finally:
        server.stop()


def test_working_set_list_filter_paths():
    """fetch_working_set_list forwards filtered paths argument to the callback."""
    received_paths = None

    def handler(paths: Optional[List[str]]) -> Dict[str, Any]:
        nonlocal received_paths
        received_paths = paths
        return {"total_count": len(paths or []), "clips": []}

    server = SnapshotServer(
        get_snapshot=lambda: {},
        get_working_set=handler,
    )
    server.start()
    try:
        res = fetch_working_set_list(LOOPBACK_HOST, server.port, server.token, paths=["C:/videos/test1.mp4"])
        assert received_paths == ["C:/videos/test1.mp4"]
        assert res["total_count"] == 1
    finally:
        server.stop()


def test_working_set_list_not_configured():
    """fetch_working_set_list raises SnapshotError when get_working_set is None."""
    server = SnapshotServer(
        get_snapshot=lambda: {},
    )
    server.start()
    try:
        with pytest.raises(SnapshotError) as exc_info:
            fetch_working_set_list(LOOPBACK_HOST, server.port, server.token)
        assert exc_info.value.code == "not_found"
    finally:
        server.stop()


def test_working_set_update_success_two_line_large_payload():
    """send_working_set_update sends two-line framing with payload > 256 bytes."""
    received_updates = None
    received_preserve_focused = None

    def handler(updates: List[Dict[str, Any]], preserve_focused: bool, deadline: float) -> Dict[str, Any]:
        nonlocal received_updates, received_preserve_focused
        received_updates = updates
        received_preserve_focused = preserve_focused
        return {
            "status": "success",
            "updated_count": len(updates),
            "preserved_conflicts": [],
            "unmatched_items": [],
            "undo_available": True,
        }

    server = SnapshotServer(
        get_snapshot=lambda: {},
        update_working_set=handler,
    )
    server.start()
    try:
        # Build payload significantly larger than 256 bytes
        large_updates = [
            {
                "clip_id": f"cr_{i:010d}",
                "path": f"C:/long/path/to/media/directory/with/lots/of/characters/video_{i:04d}.mp4",
                "movie": f"Extremely Long Movie Name Variant {i:04d}",
                "year": "2024",
                "heroines": [f"Very Long Actress Name {i} A", f"Another Long Performer Name {i} B"],
                "source": "WEB-DL",
                "scene": f"Extended Scene Tag Describing Detail {i}",
                "tmdb_movie_id": 100000 + i,
            }
            for i in range(10)
        ]
        res = send_working_set_update(LOOPBACK_HOST, server.port, server.token, updates=large_updates)
        assert res["status"] == "success"
        assert res["updated_count"] == 10
        assert received_updates == large_updates
        assert received_preserve_focused is True
    finally:
        server.stop()


def test_working_set_update_gui_busy():
    """send_working_set_update propagates gui_busy error code cleanly."""

    def handler(updates, preserve_focused, deadline):
        raise SnapshotError("Cannot apply update while a modal dialog is open", code="gui_busy")

    server = SnapshotServer(
        get_snapshot=lambda: {},
        update_working_set=handler,
    )
    server.start()
    try:
        with pytest.raises(SnapshotError) as exc_info:
            send_working_set_update(
                LOOPBACK_HOST,
                server.port,
                server.token,
                updates=[{"clip_id": "cr_1234567890", "movie": "Varisu"}],
            )
        assert exc_info.value.code == "gui_busy"
        assert "modal" in str(exc_info.value).lower()
    finally:
        server.stop()


def test_working_set_update_deadline_timeout():
    """send_working_set_update propagates timeout error code cleanly."""

    def handler(updates, preserve_focused, deadline):
        raise SnapshotError("Working set update request deadline expired", code="timeout")

    server = SnapshotServer(
        get_snapshot=lambda: {},
        update_working_set=handler,
    )
    server.start()
    try:
        with pytest.raises(SnapshotError) as exc_info:
            send_working_set_update(
                LOOPBACK_HOST,
                server.port,
                server.token,
                updates=[{"clip_id": "cr_1234567890", "movie": "Varisu"}],
            )
        assert exc_info.value.code == "timeout"
    finally:
        server.stop()
