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


def test_migration_v4_adds_phase2_columns(tmp_path):
    db_path = str(tmp_path / "fresh.db")
    db = AppDatabase(db_path)
    try:
        cols = {r["name"]: r for r in db.fetchall("PRAGMA table_info(activity_events)")}
        assert "instance_id" in cols
        assert "affected_json" in cols
        # Existing rows (written pre-v4) get the benign defaults.
        with db.transaction() as conn:
            conn.execute(
                "INSERT INTO activity_events (created_at, actor, operation, summary) VALUES (?, ?, ?, ?)",
                ("2026-01-01T00:00:00", "mcp", "execute", "old row"),
            )
        row = db.fetchone("SELECT instance_id, affected_json FROM activity_events")
        assert row["instance_id"] is None
        assert row["affected_json"] == "{}"
    finally:
        db.close()


def test_migration_v3_to_v5_upgrade_preserves_rows(tmp_path):
    """The real-user upgrade path: a v3 database opens cleanly as v5.

    Applies migrations 1-3 ONLY through the real MigrationEngine entries,
    writes activity rows under the v3 schema, then reopens via AppDatabase
    (which runs MigrationEngine.apply_all on init — the actual production
    path). The v4 step must add instance_id/affected_json with benign
    defaults, the v5 step must add revision columns defaulting to 1, and
    every pre-existing row must survive; a second reopen must be a no-op
    (idempotent).
    """
    import sqlite3
    import time

    from database.schema import MIGRATIONS

    db_path = str(tmp_path / "v3.db")
    conn = sqlite3.connect(db_path)
    try:
        # Migrations 1-3 only, in exactly the pattern apply_all() uses.
        for ver, name, fn in MIGRATIONS:
            if ver > 3:
                break
            with conn:
                fn(conn)
                conn.execute(
                    "INSERT INTO schema_migrations (version, name, applied_at) VALUES (?, ?, ?)",
                    (ver, name, time.strftime("%Y-%m-%dT%H:%M:%S")),
                )
        # Activity rows written under the v3 schema (no v4 columns yet).
        with conn:
            for i in range(3):
                conn.execute(
                    "INSERT INTO activity_events (created_at, actor, operation, summary) VALUES (?, ?, ?, ?)",
                    ("2026-01-01T00:00:00", "mcp", "execute", f"old row {i}"),
                )
        # The merged MigrationEngine has no get_current_version (removed as
        # dead code on the main lineage); read the ledger directly.
        current = conn.execute("SELECT COALESCE(MAX(version), 0) FROM schema_migrations").fetchone()[0]
        assert current == 3
    finally:
        conn.close()

    # Reopen the production way: AppDatabase applies pending migrations.
    db = AppDatabase(db_path)
    try:
        versions = [r[0] for r in db.fetchall("SELECT version FROM schema_migrations ORDER BY version")]
        # v4 lands alongside v5 (revision columns), v6 (data-edit undo
        # capture), v7 (rename_item_undo_state), v8 (clip identity),
        # v9 (content_type), and v10 (data-edit undo groups).
        assert versions == [1, 2, 3, 4, 5, 6, 7, 8, 9, 10]
        rows = db.fetchall("SELECT summary, instance_id, affected_json FROM activity_events ORDER BY id")
        assert [r["summary"] for r in rows] == [f"old row {i}" for i in range(3)]
        assert all(r["instance_id"] is None for r in rows)
        assert all(r["affected_json"] == "{}" for r in rows)
    finally:
        db.close()

    # Idempotent reopen: no double-apply, rows untouched.
    db = AppDatabase(db_path)
    try:
        versions = [r[0] for r in db.fetchall("SELECT version FROM schema_migrations ORDER BY version")]
        assert versions == [1, 2, 3, 4, 5, 6, 7, 8, 9, 10]
        rows = db.fetchall("SELECT summary, instance_id, affected_json FROM activity_events ORDER BY id")
        assert len(rows) == 3
        assert all(r["instance_id"] is None and r["affected_json"] == "{}" for r in rows)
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
    # Phase 2 columns default benignly when not supplied.
    assert events[0].instance_id is None
    assert events[0].affected == {}
    assert repo.since(1)[0].id == 2
    assert repo.since(2) == []


def test_record_stamps_instance_id_and_affected(cp):
    repo = cp.activity_repo
    event = repo.record(
        "user",
        "gui.execute",
        "Renamed 1 file(s)",
        affected={"moves": [{"old": "a.mp4", "new": "b.mp4"}]},
        instance_id="12345-6789",
    )
    assert event.instance_id == "12345-6789"
    assert event.affected == {"moves": [{"old": "a.mp4", "new": "b.mp4"}]}
    row = repo.since(0)[0]
    assert row.actor == "user"
    assert row.operation == "gui.execute"
    assert row.instance_id == "12345-6789"
    assert row.affected == {"moves": [{"old": "a.mp4", "new": "b.mp4"}]}
    # The raw JSON survives a second read too.
    raw = cp.db.fetchone("SELECT instance_id, affected_json FROM activity_events WHERE id = ?", (row.id,))
    assert raw["instance_id"] == "12345-6789"
    assert '"old": "a.mp4"' in raw["affected_json"]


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


def test_execute_records_affected_moves(cp, tmp_path):
    clips = make_clips(tmp_path, n=2)
    plan = op_plan(cp, [clips], movie="Test Movie", year="2022")
    op_execute(cp, plan, confirmed=True)
    event = cp.activity_repo.since(0)[0]
    moves = event.affected["moves"]
    # Each clip carries its own minted identity, so both plan to distinct
    # names and both are affected moves.
    assert len(moves) == 2
    assert moves[0]["old"] == str(tmp_path / "clips" / "clip00.mp4")
    assert "Test.Movie.2022" in moves[0]["new"]
    assert moves[0]["new"].endswith(".mp4")
    assert all(move["new"] != moves[0]["new"] for move in moves[1:])
    # No instance targeting on this plane: stamped None.
    assert event.instance_id is None


def test_undo_records_reversed_affected_moves(cp, tmp_path):
    clips = make_clips(tmp_path, n=1)
    plan = op_plan(cp, [clips], movie="Test Movie", year="2022")
    result = op_execute(cp, plan, confirmed=True)
    op_undo(cp, result["batch_id"], confirmed=True)
    undo_event = cp.activity_repo.since(0)[1]
    assert undo_event.operation == "undo"
    moves = undo_event.affected["moves"]
    assert len(moves) == 1
    # The undo moved new -> old, so affected reports old=dst, new=src.
    assert moves[0]["old"].endswith(".mp4") and "Test.Movie.2022" in moves[0]["old"]
    assert moves[0]["new"] == str(tmp_path / "clips" / "clip00.mp4")


def test_record_activity_stamps_plane_instance_id(cp, tmp_path):
    from dataclasses import replace

    from control_plane import op_execute, op_plan

    clips = make_clips(tmp_path, n=1)
    plan = op_plan(cp, [clips], movie="Test Movie", year="2022")
    targeted = replace(cp, instance_id="12345-6789")
    op_execute(targeted, plan, confirmed=True)
    event = cp.activity_repo.since(0)[0]
    assert event.instance_id == "12345-6789"


def test_codebook_add_records_affected_ids(cp):
    from control_plane import op_codebook_add

    op_codebook_add(cp, name="Test Actress", code="HN42", confirmed=True)
    event = cp.activity_repo.since(0)[0]
    assert event.operation == "codebook_add"
    model = cp.actress_repo.get_by_name("Test Actress")
    assert model is not None and model.id is not None
    assert event.affected == {"codebook_ids": [model.id]}


def test_amortized_prune_keeps_10000_rows(cp):
    """Prune fires only on row ids divisible by 500, as a PK-bound delete."""
    from database.activity_repo import FEED_RETENTION_ROWS

    repo = cp.activity_repo
    rows = [("2026-01-01T00:00:00", "mcp", "execute", "bulk") for _ in range(FEED_RETENTION_ROWS - 1)]
    with cp.db.transaction() as conn:
        conn.executemany(
            "INSERT INTO activity_events (created_at, actor, operation, summary) VALUES (?, ?, ?, ?)",
            rows,
        )
    assert repo.latest_id() == FEED_RETENTION_ROWS - 1
    # This row lands on id 10000 -> divisible by 500 -> prune deletes id <= 0: no-op.
    repo.record("mcp", "execute", "row 10000")
    assert repo.latest_id() == FEED_RETENTION_ROWS
    # Grow past the retention window, then land on the next multiple of 500.
    more = [("2026-01-01T00:00:00", "mcp", "execute", "bulk") for _ in range(499)]
    with cp.db.transaction() as conn:
        conn.executemany(
            "INSERT INTO activity_events (created_at, actor, operation, summary) VALUES (?, ?, ?, ?)",
            more,
        )
    repo.record("mcp", "execute", "row 10500")
    remaining = cp.db.fetchone("SELECT COUNT(*) AS n, MIN(id) AS lo FROM activity_events")
    assert remaining["n"] == FEED_RETENTION_ROWS
    assert remaining["lo"] == 501
    # A row NOT on a multiple of 500 never prunes.
    repo.record("mcp", "execute", "row 10501")
    assert cp.db.fetchone("SELECT COUNT(*) AS n FROM activity_events")["n"] == FEED_RETENTION_ROWS + 1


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
        assert "[mcp] Renamed 2 file(s)" in gui.statusBar().currentMessage()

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


def test_gui_user_activity_helper_logs_actor_and_instance(tmp_path):
    """The GUI's own action hook: actor="user", the GUI's instance_id, affected."""
    from data_directory import DataDirectory
    from rename_app import ClipRenamerApp

    dd = DataDirectory(root=tmp_path / "data")
    gui = ClipRenamerApp(data_dir=dd)
    try:
        assert gui.gui_instance_id is None  # set by main() after registration
        gui.gui_instance_id = "99999-1111"
        gui._record_user_activity(
            "gui.clip_edit",
            "Bulk-edited 2 clip(s)",
            affected={"paths": ["/a.mp4", "/b.mp4"]},
        )
        event = gui.activity_repo.since(0)[0]
        assert event.actor == "user"
        assert event.operation == "gui.clip_edit"
        assert event.instance_id == "99999-1111"
        assert event.affected == {"paths": ["/a.mp4", "/b.mp4"]}
        assert event.details == {}
    finally:
        gui.db.close()


def test_gui_user_activity_never_breaks_the_operation(tmp_path):
    """A failing feed write must not break a GUI operation."""
    from data_directory import DataDirectory
    from rename_app import ClipRenamerApp

    dd = DataDirectory(root=tmp_path / "data")
    gui = ClipRenamerApp(data_dir=dd)
    try:
        gui.activity_repo.db.close()  # sabotage the feed's connection
        # Must not raise even though the insert is guaranteed to fail.
        gui._record_user_activity("gui.execute", "Renamed 1 file(s)")
    finally:
        pass


def test_gui_poll_toasts_but_does_not_rebuild(tmp_path):
    """Own gui.* rows toast but don't rebuild this window's cached state.

    The GUI already knows its own state — a self-refresh would be a no-op
    at best. Phase 4's cross-instance rescan is the only consumer that reads
    instance_id/affected, and it comes later.
    """
    from control_plane import build_control_plane, ACTOR_MCP
    from data_directory import DataDirectory
    from rename_app import ClipRenamerApp

    dd = DataDirectory(root=tmp_path / "data")
    cp = build_control_plane(data_dir=str(dd.root), actor=ACTOR_MCP)
    try:
        gui = ClipRenamerApp(data_dir=dd)
        gui.gui_instance_id = "99999-1111"
        gui._record_user_activity(
            "gui.execute",
            "Renamed 1 file(s)",
            affected={"moves": [{"old": "a.mp4", "new": "b.mp4"}]},
        )
        before = gui.rename_history
        gui._poll_activity_events()
        # Same cached list object contents; the toast names the user actor.
        assert gui.rename_history == before
        assert "[user] Renamed 1 file(s)" in gui.statusBar().currentMessage()
    finally:
        cp.db.close()
        gui.db.close()
