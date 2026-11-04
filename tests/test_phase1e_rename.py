"""Phase 1e (unified-plane design): rename through op_execute.

Covers the collision callback contract (overwrite / skip / no-callback
coercion / throwing callback), the GUI door's unification (in
test_execute_parity.py), and CLI plan retention (item 13, documented
default: 50 most recent plan JSONs).
"""

import os
import re
import sys
import time

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from control_plane import PLAN_RETENTION_COUNT, build_control_plane, op_execute, op_plan, save_plan


@pytest.fixture
def plane(tmp_path):
    p = build_control_plane(data_dir=str(tmp_path / "data"))
    yield p
    p.db.close()


def _planned_collision(plane, clips):
    """Plan one rename, then plant a file at its destination."""
    src = clips / "src.mkv"
    src.write_bytes(b"src-content")
    plan = op_plan(plane, files=[str(src)], movie="Film", year="2020")
    # op_plan defaults to "skip" (as do CLI/MCP) and cannot emit "ask";
    # op_execute calls on_collision only when the plan strategy is "ask"
    # (the GUI door's strategy). Hand-set it so the callback is exercised.
    plan["collision_strategy"] = "ask"
    dst = plan["items"][0]["dst"]
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    with open(dst, "wb") as f:
        f.write(b"dst-content")
    return plan, str(src), dst


def test_collision_callback_overwrite(plane, tmp_path):
    clips = tmp_path / "clips"
    clips.mkdir()
    plan, _src, dst = _planned_collision(plane, clips)
    result = op_execute(plane, plan, confirmed=True, on_collision=lambda s, d: "overwrite")
    assert result["renamed"] == 1
    assert open(dst, "rb").read() == b"src-content"


def test_collision_callback_skip_and_coercion(plane, tmp_path):
    clips = tmp_path / "clips"
    clips.mkdir()
    plan, _src, dst = _planned_collision(plane, clips)
    result = op_execute(plane, plan, confirmed=True, on_collision=lambda s, d: "skip")
    assert result["renamed"] == 0 and result["skipped"] == 1
    assert open(dst, "rb").read() == b"dst-content"

    plan2, _src2, dst2 = _planned_collision(plane, clips)
    # No callback + ask: the coercion is preserved, and now reported.
    result2 = op_execute(plane, plan2, confirmed=True)
    assert result2["collision_strategy"] == "skip"
    assert result2["renamed"] == 0 and result2["skipped"] == 1


def test_collision_callback_throwing_is_skip_not_abort(plane, tmp_path):
    clips = tmp_path / "clips"
    clips.mkdir()
    plan, _src, dst = _planned_collision(plane, clips)

    def _boom(src, dst):
        raise RuntimeError("prompt exploded")

    result = op_execute(plane, plan, confirmed=True, on_collision=_boom)
    assert result["renamed"] == 0 and result["skipped"] == 1
    assert open(dst, "rb").read() == b"dst-content"


def test_plan_retention_keeps_fifty_newest(plane, tmp_path):
    assert PLAN_RETENTION_COUNT == 50
    plans_dir = plane.plans_dir
    plans_dir.mkdir(parents=True, exist_ok=True)
    base = time.time() - 10000
    ids = []
    for i in range(55):
        pid = f"{i:012x}"
        ids.append(pid)
        save_plan(plane, {"plan_id": pid, "items": []})
        os.utime(plans_dir / f"{pid}.json", (base + i, base + i))
    (plans_dir / "notes.json").write_text("{}")
    newest = save_plan(plane, {"items": []})
    # Count only plan-id stems (12 hex chars): notes.json is a foreign
    # file that pruning must spare, so it must not inflate the count.
    remaining = {p.stem for p in plans_dir.glob("*.json") if re.fullmatch(r"[0-9a-f]{12}", p.stem)}
    assert len(remaining) == 50
    assert newest in remaining  # the just-saved plan is never pruned
    assert (plans_dir / "notes.json").exists()  # foreign files are never pruned
    for pid in ids[:6]:
        assert pid not in remaining  # the six oldest pruned
    assert ids[6] in remaining
