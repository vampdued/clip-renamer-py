"""tests/test_mcp_working_set_tools.py — Unit tests for working_set.list and working_set.update MCP tools."""

import json
import os
import sys
from typing import Any, Dict, List

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from clip_mcp.server import tool_working_set_list, tool_working_set_update
from control_plane import ACTOR_MCP, build_control_plane
import instance_registry
from snapshot_transport import (
    SnapshotError,
    SnapshotServer,
)


@pytest.fixture
def cp(tmp_path):
    data = tmp_path / "data"
    data.mkdir()
    plane = build_control_plane(data_dir=str(data), actor=ACTOR_MCP)
    yield plane
    plane.db.close()


@pytest.fixture
def isolated_registry(tmp_path, monkeypatch):
    reg_dir = tmp_path / "reg"
    reg_dir.mkdir()
    monkeypatch.setenv("XDG_DATA_HOME", str(reg_dir))
    yield reg_dir


def loads_json(s: str) -> Dict[str, Any]:
    return json.loads(s)


def test_working_set_list_no_instance(cp, isolated_registry):
    """When no GUI instance is registered, tool_working_set_list returns a clear not_found error."""
    resp = loads_json(tool_working_set_list(cp))
    assert "error" in resp
    assert resp["error"]["code"] == "not_found"
    assert "No live GUI instance is registered" in resp["error"]["message"]


def test_working_set_list_success(cp, isolated_registry):
    """When a single GUI instance is registered, tool_working_set_list auto-targets and returns working set."""
    dummy_payload = {
        "project_path": "C:/videos/proj.crproj",
        "is_dirty": False,
        "total_count": 1,
        "clips": [
            {
                "row_index": 0,
                "path": "C:/videos/clip1.mp4",
                "clip_id": "cr_test000001",
                "movie": "Test Movie",
                "year": "2024",
                "heroines": ["Heroine A"],
                "source": "WEB-DL",
                "format": "AVC",
                "resolution": "1080p",
                "scene": "Scene 1",
                "proposed_name": "Test.Movie.2024.1080p.WEB-DL.AVC.HA0.cr_test000001.mp4",
            }
        ],
    }

    server = SnapshotServer(
        get_snapshot=lambda: {},
        get_working_set=lambda paths: dummy_payload,
    )
    server.start()
    try:
        instance_registry.register_instance(
            str(cp.data_dir.root),
            snapshot_port=server.port,
            snapshot_token=server.token,
        )
        resp = loads_json(tool_working_set_list(cp))
        assert "error" not in resp
        assert resp["total_count"] == 1
        assert resp["clips"] == dummy_payload["clips"]
        assert resp["data_dir"] == str(cp.data_dir.root)
    finally:
        server.stop()


def test_working_set_update_success(cp, isolated_registry):
    """When a single GUI instance is registered, tool_working_set_update forwards payload and returns result."""
    received = {}

    def handler(updates: List[Dict[str, Any]], preserve_focused: bool, deadline: float) -> Dict[str, Any]:
        received["updates"] = updates
        received["preserve_focused"] = preserve_focused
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
        instance_registry.register_instance(
            str(cp.data_dir.root),
            snapshot_port=server.port,
            snapshot_token=server.token,
        )
        test_updates = [{"clip_id": "cr_test000001", "movie": "Updated Movie"}]
        resp = loads_json(tool_working_set_update(cp, updates=test_updates, preserve_focused=True, confirm=True))
        assert "error" not in resp
        assert resp["status"] == "success"
        assert resp["updated_count"] == 1
        assert resp["data_dir"] == str(cp.data_dir.root)
        assert received["updates"] == test_updates
        assert received["preserve_focused"] is True
    finally:
        server.stop()


def test_working_set_update_gui_busy(cp, isolated_registry):
    """When GUI rejects with gui_busy (modal open), tool_working_set_update propagates gui_busy code."""

    def handler(updates, preserve_focused, deadline):
        raise SnapshotError("Cannot apply update while a modal dialog is open", code="gui_busy")

    server = SnapshotServer(
        get_snapshot=lambda: {},
        update_working_set=handler,
    )
    server.start()
    try:
        instance_registry.register_instance(
            str(cp.data_dir.root),
            snapshot_port=server.port,
            snapshot_token=server.token,
        )
        resp = loads_json(tool_working_set_update(cp, updates=[{"clip_id": "cr_test"}], confirm=True))
        assert "error" in resp
        assert resp["error"]["code"] == "gui_busy"
        assert resp["data_dir"] == str(cp.data_dir.root)
    finally:
        server.stop()


def test_working_set_explicit_instance_targeting_missing(cp, isolated_registry):
    """Specifying an unknown instance_id raises clean not_found."""
    resp = loads_json(tool_working_set_list(cp, instance_id="nonexistent-instance-id"))
    assert "error" in resp
    assert resp["error"]["code"] == "not_found"
    assert "Unknown or stale instance_id" in resp["error"]["message"]
