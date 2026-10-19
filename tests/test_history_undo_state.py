"""tests/test_history_undo_state.py — Per-item undo state: migration v4, partial undo, re-apply."""

import os
import sqlite3
import sys
import tempfile

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from database.connection import AppDatabase
from database.history_repo import HistoryRepository, RenameBatchModel, RenameItemModel
from database.schema import MIGRATIONS, MigrationEngine


@pytest.fixture
def temp_db():
    with tempfile.TemporaryDirectory() as tmpdir:
        db = AppDatabase(os.path.join(tmpdir, "test.db"))
        yield db
        db.close()


def test_v4_migration_backfills_sealed_batches(tmp_path):
    """A database created before v4 gains per-item state, sealed batches backfilled."""
    db_path = str(tmp_path / "legacy.db")
    conn = sqlite3.connect(db_path)
    for version, name, migrate in MIGRATIONS[:3]:
        with conn:
            migrate(conn)
            conn.execute(
                "INSERT INTO schema_migrations (version, name, applied_at) VALUES (?, ?, ?)",
                (version, name, "2026-01-01T00:00:00"),
            )
    with conn:
        conn.execute(
            "INSERT INTO rename_batches (batch_uuid, timestamp, total_files, strategy_used, is_undone)"
            " VALUES ('sealed', '2026-01-01T00:00:00', 1, 'ask', 1)"
        )
        conn.execute(
            "INSERT INTO rename_items (batch_id, src_path, dst_path, status) VALUES (1, 'a.mkv', 'A.mkv', 'success')"
        )
        conn.execute(
            "INSERT INTO rename_batches (batch_uuid, timestamp, total_files, strategy_used, is_undone)"
            " VALUES ('open', '2026-01-01T00:00:00', 1, 'ask', 0)"
        )
        conn.execute(
            "INSERT INTO rename_items (batch_id, src_path, dst_path, status) VALUES (2, 'b.mkv', 'B.mkv', 'success')"
        )
    conn.close()

    conn = sqlite3.connect(db_path)
    assert MigrationEngine.apply_all(conn) == 1
    rows = conn.execute("SELECT batch_id, undo_state FROM rename_items ORDER BY id").fetchall()
    conn.close()
    assert rows == [(1, "undone"), (2, "applied")]


def test_partial_undo_does_not_seal_the_batch(temp_db, tmp_path):
    """A failed item stays addressable: the batch opens until every item is undone."""
    repo = HistoryRepository(temp_db)
    a_src, a_dst = tmp_path / "one.mkv", tmp_path / "One Renamed.mkv"
    b_src, b_dst = tmp_path / "two.mkv", tmp_path / "Two Renamed.mkv"
    a_dst.write_text("a")  # only "one" sits at its renamed location

    batch = repo.record_batch(
        RenameBatchModel(
            timestamp="2026-10-15T10:00:00",
            total_files=2,
            items=[
                RenameItemModel(src_path=str(a_src), dst_path=str(a_dst), status="renamed"),
                RenameItemModel(src_path=str(b_src), dst_path=str(b_dst), status="renamed"),
            ],
        )
    )

    success, issues = repo.undo_batch(batch.id)
    assert success == 1
    assert len(issues) == 1 and "missing" in issues[0].lower()

    midway = repo.get_batch(batch.id)
    assert midway.is_undone is False  # partial undo must not seal the batch
    assert [item.undo_state for item in midway.items] == ["undone", "applied"]
    assert a_src.exists() and not a_dst.exists()
    assert not b_src.exists()

    # The file is restored (by the user or a relink): the rest is still undoable.
    b_dst.write_text("b")
    success, issues = repo.undo_batch(batch.id)
    assert success == 1 and issues == []

    final = repo.get_batch(batch.id)
    assert final.is_undone is True and final.undone_at is not None
    assert b_src.exists() and not b_dst.exists()

    # Third attempt: nothing left to undo.
    success, issues = repo.undo_batch(batch.id)
    assert success == 0
    assert "already been undone" in issues[0]


def test_reapply_moves_files_back_and_clears_the_seal(temp_db, tmp_path):
    """Re-apply is the redo of undo: files, NFOs, and item state all move back."""
    repo = HistoryRepository(temp_db)
    src, dst = tmp_path / "orig.mkv", tmp_path / "renamed.mkv"
    dst_nfo = tmp_path / "renamed.nfo"
    dst.write_text("video")
    dst_nfo.write_text("nfo")

    batch = repo.record_batch(
        RenameBatchModel(
            timestamp="2026-10-15T12:00:00",
            total_files=1,
            items=[
                RenameItemModel(
                    src_path=str(src),
                    dst_path=str(dst),
                    status="renamed",
                    nfo_path=str(dst_nfo),
                )
            ],
        )
    )

    assert repo.undo_batch(batch.id) == (1, [])
    assert src.exists() and (tmp_path / "orig.nfo").exists()

    success, issues = repo.reapply_batch(batch.id)
    assert (success, issues) == (1, [])
    assert dst.exists() and dst_nfo.exists() and not src.exists()
    reapplied = repo.get_batch(batch.id)
    assert reapplied.is_undone is False
    assert reapplied.items[0].undo_state == "applied"

    # Nothing left to re-apply.
    success, issues = repo.reapply_batch(batch.id)
    assert success == 0
    assert "nothing to re-apply" in issues[0]

    # A blocked re-apply (occupied destination) reports and stays undone.
    assert repo.undo_batch(batch.id) == (1, [])
    dst.write_text("someone else")
    success, issues = repo.reapply_batch(batch.id)
    assert success == 0 and len(issues) == 1
    assert repo.get_batch(batch.id).items[0].undo_state == "undone"


def test_renamed_items_since_skips_undone_items(temp_db):
    """Rename-following sees only files still sitting at their renamed paths."""
    repo = HistoryRepository(temp_db)
    batch = repo.record_batch(
        RenameBatchModel(
            timestamp="2026-10-15T10:00:00",
            total_files=2,
            items=[
                RenameItemModel(src_path="a.mkv", dst_path="A.mkv", status="renamed"),
                RenameItemModel(src_path="b.mkv", dst_path="B.mkv", status="renamed"),
            ],
        )
    )
    assert repo.renamed_items_since("2026-10-15T10:00:00") == [("a.mkv", "A.mkv"), ("b.mkv", "B.mkv")]

    repo.mark_items_undone([int(batch.items[0].id)])
    assert repo.renamed_items_since("2026-10-15T10:00:00") == [("b.mkv", "B.mkv")]

    repo.mark_items_applied([int(batch.items[0].id)])
    assert repo.renamed_items_since("2026-10-15T10:00:00") == [("a.mkv", "A.mkv"), ("b.mkv", "B.mkv")]
