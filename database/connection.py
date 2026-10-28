"""database/connection.py — Thread-safe SQLite connection management with WAL mode and transaction support."""

from __future__ import annotations

import logging
import os
import sqlite3
import threading
from contextlib import contextmanager
from typing import Any, Generator, List, Optional, Sequence, Union

from .schema import MigrationEngine

logger = logging.getLogger(__name__)

_DEFAULT_DB_NAME = "clip_renamer.db"


class AppDatabase:
    """Encapsulates a SQLite connection with WAL mode, foreign keys, and thread safety."""

    def __init__(self, db_path: str = _DEFAULT_DB_NAME) -> None:
        self.db_path = os.path.abspath(db_path)
        os.makedirs(os.path.dirname(self.db_path), exist_ok=True)
        self._lock = threading.RLock()
        self._tx_depth = 0

        self._conn = sqlite3.connect(
            self.db_path,
            check_same_thread=False,
            timeout=30.0,
        )
        self._conn.row_factory = sqlite3.Row

        # Performance and integrity pragmas
        with self._lock:
            self._conn.execute("PRAGMA foreign_keys = ON;")
            self._conn.execute("PRAGMA journal_mode = WAL;")
            self._conn.execute("PRAGMA synchronous = NORMAL;")
            self._conn.execute("PRAGMA busy_timeout = 30000;")

        # Automatically apply versioned migrations on initialize
        self._initialize_schema()

    def _initialize_schema(self) -> None:
        with self._lock:
            applied = MigrationEngine.apply_all(self._conn)
            if applied > 0:
                logger.info("Applied %d schema migration(s) to %s", applied, self.db_path)

    def _ensure_connected(self) -> None:
        try:
            self._conn.execute("SELECT 1")
        except (sqlite3.ProgrammingError, sqlite3.OperationalError):
            self._conn = sqlite3.connect(
                self.db_path,
                check_same_thread=False,
                timeout=30.0,
            )
            self._conn.row_factory = sqlite3.Row
            self._conn.execute("PRAGMA foreign_keys = ON;")
            self._conn.execute("PRAGMA journal_mode = WAL;")
            self._conn.execute("PRAGMA synchronous = NORMAL;")
            self._conn.execute("PRAGMA busy_timeout = 30000;")

    @property
    def connection(self) -> sqlite3.Connection:
        with self._lock:
            self._ensure_connected()
            return self._conn

    @contextmanager
    def transaction(self) -> Generator[sqlite3.Connection, None, None]:
        """Context manager executing block inside a thread-safe atomic transaction with nested savepoints."""
        with self._lock:
            self._ensure_connected()
            depth = self._tx_depth
            if depth == 0:
                self._conn.execute("BEGIN")
            else:
                self._conn.execute(f"SAVEPOINT sp_{depth}")
            self._tx_depth += 1
            try:
                yield self._conn
                self._tx_depth -= 1
                if depth == 0:
                    self._conn.commit()
                else:
                    self._conn.execute(f"RELEASE SAVEPOINT sp_{depth}")
            except Exception:
                self._tx_depth = depth
                if depth == 0:
                    self._conn.rollback()
                else:
                    self._conn.execute(f"ROLLBACK TO SAVEPOINT sp_{depth}")
                raise

    def execute(self, sql: str, params: Union[Sequence[Any], dict] = ()) -> sqlite3.Cursor:
        """Executes a single SQL statement guarded by lock."""
        with self._lock:
            self._ensure_connected()
            return self._conn.execute(sql, params)

    def executemany(self, sql: str, seq_of_params: Sequence[Union[Sequence[Any], dict]]) -> sqlite3.Cursor:
        """Executes SQL against parameter sequence guarded by lock."""
        with self._lock:
            self._ensure_connected()
            return self._conn.executemany(sql, seq_of_params)

    def fetchone(self, sql: str, params: Union[Sequence[Any], dict] = ()) -> Optional[sqlite3.Row]:
        """Convenience method to execute and fetch a single row."""
        with self._lock:
            self._ensure_connected()
            cur = self._conn.execute(sql, params)
            return cur.fetchone()

    def fetchall(self, sql: str, params: Union[Sequence[Any], dict] = ()) -> List[sqlite3.Row]:
        """Convenience method to execute and fetch all rows."""
        with self._lock:
            self._ensure_connected()
            cur = self._conn.execute(sql, params)
            return cur.fetchall()

    def close(self) -> None:
        """Closes the underlying SQLite connection safely."""
        with self._lock:
            try:
                self._conn.close()
            except Exception as e:
                logger.debug("Database close error: %s", e)


def get_database(db_path: str) -> AppDatabase:
    """Returns a fresh AppDatabase for the given path.

    There is deliberately no singleton: every caller passes an explicit path
    and owns its instance's lifecycle (F-097). The old global instance and
    reset_database_instance were unreachable from app code.
    """
    return AppDatabase(db_path)
