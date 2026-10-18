"""tests/test_activity_events.py — the live activity feed: migration, recording, polling."""

import pytest

from control_plane import ACTOR_CLI, ACTOR_MCP, build_control_plane, op_execute, op_plan, op_undo
from database import AppDatabase


@pytest.fixture
def cp(tmp_path):
    data = tmp_path / "data"
    data.mkdir()
    plane = build_control_plane(data_dir=str(data), actor=ACTOR_MCP)
    yield plane
    plane.db.close()


def make_clips(tmp_path, n=2):
    d = tmp_path / "clips"
    d.mkdir(exist_ok=True)
    for i in range(n):
        (d / f"clip{i:02d}.mp4").write_bytes(b"\x00" * 32)
    return str(d)


def test_migration_v3_creates_activity_events_table(tmp_path):
    db_path = str(tmp_path / "fresh.db")
    db = AppDatabase(db_path)
    try:
        tables = [r[0] for r in db.fetchall("SELECT name FROM sqlite_master WHERE type='table'")]
        assert "activity_events" in tables
        versions = [r[0] for r in db.fetchall("SELECT version FROM schema_migrations ORDER BY version")]
        assert 3 in versions
    finally:
        db.close()


def test_record_and_list_since(cp):
    repo = cp.activity_repo
    assert repo.latest_id() == 0
    e1 = repo.record("mcp", "execute", "Renamed 2 file(s)", {"renamed": 2})
    e2 = repo.record("cli", "undo", "Undid batch #1")
    assert e1.id == 1 and e2.id == 2
    assert repo.latest_id() == 2
    events = repo.since(0)
    assert [e.operation for e in events] == ["execute", "undo"]
    assert events[0].actor == "mcp"
    assert events[0].details == {"renamed": 2}
    assert repo.since(1)[0].id == 2
    assert repo.since(2) == []


def test_execute_records_event_with_actor(cp, tmp_path):
    clips = make_clips(tmp_path, n=1)
    plan = op_plan(cp, [clips], movie="Test Movie", year="2022")
    result = op_execute(cp, plan, confirmed=True)
    assert result["renamed"] == 1
    events = cp.activity_repo.since(0)
    assert len(events) == 1
    assert events[0].actor == ACTOR_MCP
    assert events[0].operation == "execute"
    assert "1 file(s)" in events[0].summary
    assert events[0].details["batch_id"] == result["batch_id"]


def test_undo_records_event(cp, tmp_path):
    clips = make_clips(tmp_path, n=1)
    plan = op_plan(cp, [clips], movie="Test Movie", year="2022")
    result = op_execute(cp, plan, confirmed=True)
    op_undo(cp, result["batch_id"], confirmed=True)
    ops = [e.operation for e in cp.activity_repo.since(0)]
    assert ops == ["execute", "undo"]
    assert cp.activity_repo.since(0)[1].actor == ACTOR_MCP


def test_cli_actor_recorded(tmp_path):
    data = tmp_path / "cdata"
    data.mkdir()
    cli_plane = build_control_plane(data_dir=str(data), actor=ACTOR_CLI)
    try:
        clips = make_clips(tmp_path)
        plan = op_plan(cli_plane, [clips], movie="M", year="2020")
        op_execute(cli_plane, plan, confirmed=True)
        assert cli_plane.activity_repo.since(0)[0].actor == "cli"
    finally:
        cli_plane.db.close()


def test_refused_operations_record_nothing(cp, tmp_path):
    clips = make_clips(tmp_path)
    plan = op_plan(cp, [clips])
    from control_plane import ConfirmationRequiredError

    with pytest.raises(ConfirmationRequiredError):
        op_execute(cp, plan, confirmed=False)
    assert cp.activity_repo.since(0) == []


def test_poll_pattern_rebuild_semantics(cp, tmp_path):
    """The GUI poll pattern: since(last_id) -> rebuild from repos, not caches."""
    clips = make_clips(tmp_path)
    last_id = cp.activity_repo.latest_id()
    plan = op_plan(cp, [clips], movie="M", year="2020")
    op_execute(cp, plan, confirmed=True)
    new_events = cp.activity_repo.since(last_id)
    assert len(new_events) == 1
    # A GUI rebuild would now re-read history from the repo:
    batches = cp.history_repo.get_all_batches(limit=1, chronological=False)
    assert batches[0].id == new_events[0].details["batch_id"]


def test_gui_poll_rebuilds_history_on_execute_and_undo(tmp_path):
    """The live view: the running GUI picks up CLI/MCP mutations via the feed.

    Execute rebuilds the history cache and toasts; undo does the same
    (regression: undo events used to toast but leave the cached history stale).
    """
    from control_plane import build_control_plane, op_execute, op_plan, op_undo, ACTOR_MCP
    from data_directory import DataDirectory
    from rename_app import ClipRenamerApp

    dd = DataDirectory(root=tmp_path / "data")
    cp = build_control_plane(data_dir=str(dd.root), actor=ACTOR_MCP)
    try:
        gui = ClipRenamerApp(data_dir=dd)
        assert gui.rename_history == []

        clips = make_clips(tmp_path)
        plan = op_plan(cp, [clips], movie="Test Movie", year="2022")
        res = op_execute(cp, plan, confirmed=True)

        gui._poll_activity_events()
        assert len(gui.rename_history) == 1
        assert "[mcp] Renamed 1 file(s)" in gui.statusBar().currentMessage()

        # Polling again with no new events changes nothing.
        gui._poll_activity_events()
        assert len(gui.rename_history) == 1

        op_undo(cp, batch_id=res["batch_id"], confirmed=True)
        gui._poll_activity_events()
        assert len(gui.rename_history) == 1
        assert gui.rename_history[0]["is_undone"] is True
        assert "[mcp] Undid batch #1" in gui.statusBar().currentMessage()
    finally:
        cp.db.close()
        gui.db.close()
