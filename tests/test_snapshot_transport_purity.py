"""tests/test_snapshot_transport_purity.py — Phase 1 (F-120): DB byte-purity at the transport seam.

The snapshot path is contractually read-only ("observation-only"). The old
100x purity tests hashed every table through the full window + loopback
stack, so a future impurity would be debugged at the wrong layer. This pins
the property where it lives — SnapshotServer/fetch_snapshot driven by a stub
provider — with no Qt, no window, and no instance registry.

Companion change (see MODIFICATIONS.md): the DB-hash assertions are removed
from test_gui_snapshot.py's two 100x tests; the registry-bytes and
snapshot-equality assertions there stay.
"""

import hashlib
import sqlite3

from control_plane import ACTOR_MCP, build_control_plane, op_codebook_add
from data_directory import DATABASE_NAME, DataDirectory
from snapshot_transport import SnapshotServer, fetch_snapshot


def _db_content_hash(db_path):
    """Hash of every committed row in every table (WAL-safe)."""
    con = sqlite3.connect(db_path)
    try:
        parts = []
        tables = [row[0] for row in con.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name")]
        for table in tables:
            parts.append(table)
            for row in con.execute(f'SELECT * FROM "{table}" ORDER BY rowid'):
                parts.append(repr(row))
        return hashlib.sha256("\n".join(parts).encode("utf-8")).hexdigest()
    finally:
        con.close()


PAYLOAD = {
    "selection": ["x.mp4"],
    "open_dialogs": ["history"],
    "staged_edits": {"x.mp4": {"movie": "X"}},
    "probe_queue": {"pending": 2, "active": "y.mp4"},
    "focused_table": "clips",
}


def test_transport_100x_fetch_leaves_db_untouched(tmp_path):
    target = tmp_path / "target"
    target.mkdir()
    cp = build_control_plane(data_dir=str(target), actor=ACTOR_MCP)
    op_codebook_add(cp, name="Purity Actress", code="HN999", confirmed=True)
    cp.db.close()
    db_path = str(DataDirectory(target).file(DATABASE_NAME))

    server = SnapshotServer(get_snapshot=lambda: dict(PAYLOAD)).start()
    try:
        assert server.running and server.port > 0 and server.token
        before = _db_content_hash(db_path)
        first = None
        for _ in range(100):
            payload = fetch_snapshot("127.0.0.1", server.port, server.token)
            if first is None:
                first = payload
            assert payload == first == PAYLOAD
        assert _db_content_hash(db_path) == before
    finally:
        server.stop()
