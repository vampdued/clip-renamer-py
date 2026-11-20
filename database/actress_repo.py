"""database/actress_repo.py — Domain repository for Actress entities and Codebook lookups."""

from __future__ import annotations

import json
import logging
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Union

from .connection import AppDatabase
from .revisions import StaleRevisionError

logger = logging.getLogger(__name__)


@dataclass
class ActressModel:
    """Domain model representing an actress/heroine codebook entity."""

    canonical_name: str
    code: str
    id: Optional[int] = None
    tmdb_id: Optional[int] = None
    imdb_id: Optional[str] = None
    aliases: List[str] = field(default_factory=list)
    known_for: Optional[str] = None
    biography: Optional[str] = None
    birthday: Optional[str] = None
    place_of_birth: Optional[str] = None
    profile_path: Optional[str] = None
    local_photo: Optional[str] = None
    popularity: Optional[float] = None
    is_favorite: bool = False
    tags: List[str] = field(default_factory=list)
    created_at: Optional[str] = None
    updated_at: Optional[str] = None
    #: Staleness token for Phase 6 revision-checked edits. 1 at creation,
    #: incremented by :meth:`ActressRepository.upsert` on every update.
    #: JSON-backed data (templates/settings/plans) uses a SHA-256 content
    #: hash instead; see ``control_plane`` revision helpers.
    revision: int = 1

    def to_dict(self) -> Dict[str, Any]:
        """Convert model to dictionary for legacy compatibility."""
        return {
            "canonical_name": self.canonical_name,
            "code": self.code,
            "tmdb_id": self.tmdb_id,
            "imdb_id": self.imdb_id,
            "aliases": list(self.aliases),
            "known_for": self.known_for,
            "biography": self.biography,
            "birthday": self.birthday,
            "place_of_birth": self.place_of_birth,
            "profile_path": self.profile_path,
            "local_photo": self.local_photo,
            "popularity": self.popularity,
            "is_favorite": self.is_favorite,
            "tags": list(self.tags),
            "revision": self.revision,
        }


class ActressRepository:
    """Data Access Layer for actress identity records."""

    def __init__(self, db: AppDatabase) -> None:
        self.db = db

    def _row_to_model(self, row: Any) -> ActressModel:
        aliases = []
        if row["aliases_json"]:
            try:
                parsed_a = json.loads(row["aliases_json"] or "[]")
                aliases = [str(a) for a in parsed_a if a is not None] if isinstance(parsed_a, list) else []
            except Exception:
                aliases = []

        tags = []
        if row["tags_json"]:
            try:
                parsed_t = json.loads(row["tags_json"] or "[]")
                tags = [str(t) for t in parsed_t if t is not None] if isinstance(parsed_t, list) else []
            except Exception:
                tags = []

        return ActressModel(
            id=row["id"],
            canonical_name=row["canonical_name"],
            code=row["code"],
            tmdb_id=row["tmdb_id"],
            imdb_id=row["imdb_id"],
            aliases=aliases,
            known_for=row["known_for"],
            biography=row["biography"],
            birthday=row["birthday"],
            place_of_birth=row["place_of_birth"],
            profile_path=row["profile_path"],
            local_photo=row["local_photo"],
            popularity=row["popularity"],
            is_favorite=bool(row["is_favorite"]),
            tags=tags,
            created_at=row["created_at"],
            updated_at=row["updated_at"],
            revision=int(row["revision"]) if row["revision"] is not None else 1,
        )

    def count(self) -> int:
        """Returns the total number of actress records in the database."""
        row = self.db.fetchone("SELECT COUNT(*) FROM actresses")
        return int(row[0]) if row else 0

    def get_by_id(self, actress_id: int) -> Optional[ActressModel]:
        """Retrieve an actress record by primary key."""
        row = self.db.fetchone("SELECT * FROM actresses WHERE id = ?", (actress_id,))
        return self._row_to_model(row) if row else None

    def get_by_tmdb_id(self, tmdb_id: int) -> Optional[ActressModel]:
        """Retrieve an actress record by unique TMDB ID."""
        row = self.db.fetchone("SELECT * FROM actresses WHERE tmdb_id = ?", (tmdb_id,))
        return self._row_to_model(row) if row else None

    def get_by_name(self, name: str) -> Optional[ActressModel]:
        """Finds an actress by exact canonical name or within aliases."""
        clean = name.strip()
        if not clean:
            return None

        # Exact match on canonical_name first (NOCASE index)
        row = self.db.fetchone(
            "SELECT * FROM actresses WHERE canonical_name = ? COLLATE NOCASE",
            (clean,),
        )
        if row:
            return self._row_to_model(row)

        # Check aliases
        all_rows = self.db.fetchall("SELECT * FROM actresses")
        clean_lower = clean.lower()
        for r in all_rows:
            try:
                aliases = json.loads(r["aliases_json"] or "[]")
                if isinstance(aliases, list) and any(
                    isinstance(a, str) and clean_lower == a.strip().lower() for a in aliases
                ):
                    return self._row_to_model(r)
            except Exception:
                continue

        return None

    def search_prefix(self, prefix: str, limit: int = 10) -> List[ActressModel]:
        """Finds actresses starting with or matching prefix for autocompletion."""
        prefix_clean = prefix.strip()
        if not prefix_clean:
            return []

        pattern = f"{prefix_clean}%"
        # Match canonical name prefix
        rows = self.db.fetchall(
            """
            SELECT * FROM actresses
            WHERE canonical_name LIKE ?
            ORDER BY is_favorite DESC, canonical_name ASC
            LIMIT ?
            """,
            (pattern, limit),
        )

        results = [self._row_to_model(r) for r in rows]
        if len(results) >= limit:
            return results

        # Also search aliases for matches
        seen_ids = {m.id for m in results}
        all_rows = self.db.fetchall(
            "SELECT * FROM actresses WHERE id NOT IN ({})".format(",".join(str(i) for i in seen_ids))
            if seen_ids
            else "SELECT * FROM actresses"
        )

        prefix_lower = prefix_clean.lower()
        for r in all_rows:
            try:
                aliases = json.loads(r["aliases_json"] or "[]")
                if isinstance(aliases, list) and any(
                    isinstance(a, str) and a.lower().startswith(prefix_lower) for a in aliases
                ):
                    results.append(self._row_to_model(r))
                    if len(results) >= limit:
                        break
            except Exception:
                continue

        return results

    def get_all(self, order_by: str = "canonical_name", favorites_first: bool = False) -> List[ActressModel]:
        """Retrieves all actress records, optionally ordering favorites first."""
        order_clause = "canonical_name ASC"
        if order_by == "popularity":
            order_clause = "popularity DESC, canonical_name ASC"
        elif order_by == "created_at":
            order_clause = "created_at DESC"

        if favorites_first:
            query = f"SELECT * FROM actresses ORDER BY is_favorite DESC, {order_clause}"
        else:
            query = f"SELECT * FROM actresses ORDER BY {order_clause}"

        rows = self.db.fetchall(query)
        return [self._row_to_model(r) for r in rows]

    def upsert(self, model: ActressModel) -> ActressModel:
        """Insert or update an actress record.

        The revision bump lives here and ONLY here (explicit repo code, not a
        DB trigger — triggers are invisible to tests): inserts get revision 1
        via the column default; updates run ``revision = revision + 1`` in the
        same statement, so two concurrent writers can never lose a bump. Every
        writer funnels through this method — :meth:`apply_codebook_entry`,
        :meth:`toggle_favorite`, the GUI dialogs, ``op_codebook_add``, the
        TMDB import worker, and the migrator seeder.
        """
        now = time.strftime("%Y-%m-%dT%H:%M:%S")
        aliases_json = json.dumps(model.aliases or [], ensure_ascii=False)
        tags_json = json.dumps(model.tags or [], ensure_ascii=False)

        with self.db.transaction() as conn:
            # Check if canonical name exists
            cur = conn.cursor()
            cur.execute(
                "SELECT id, created_at FROM actresses WHERE canonical_name = ? COLLATE NOCASE",
                (model.canonical_name,),
            )
            existing = cur.fetchone()

            if existing:
                actress_id = existing[0]
                created_at = existing[1] or now
                cur.execute(
                    """
                    UPDATE actresses SET
                        code = ?,
                        tmdb_id = ?,
                        imdb_id = ?,
                        aliases_json = ?,
                        known_for = ?,
                        biography = ?,
                        birthday = ?,
                        place_of_birth = ?,
                        profile_path = ?,
                        local_photo = ?,
                        popularity = ?,
                        is_favorite = ?,
                        tags_json = ?,
                        updated_at = ?,
                        revision = revision + 1
                    WHERE id = ?
                    RETURNING revision
                    """,
                    (
                        model.code,
                        model.tmdb_id,
                        model.imdb_id,
                        aliases_json,
                        model.known_for,
                        model.biography,
                        model.birthday,
                        model.place_of_birth,
                        model.profile_path,
                        model.local_photo,
                        model.popularity,
                        1 if model.is_favorite else 0,
                        tags_json,
                        now,
                        actress_id,
                    ),
                )
                model.id = actress_id
                model.created_at = created_at
                model.updated_at = now
                bumped = cur.fetchone()
                model.revision = int(bumped[0]) if bumped else 1
            else:
                cur.execute(
                    """
                    INSERT INTO actresses (
                        canonical_name, code, tmdb_id, imdb_id, aliases_json,
                        known_for, biography, birthday, place_of_birth,
                        profile_path, local_photo, popularity, is_favorite,
                        tags_json, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        model.canonical_name,
                        model.code,
                        model.tmdb_id,
                        model.imdb_id,
                        aliases_json,
                        model.known_for,
                        model.biography,
                        model.birthday,
                        model.place_of_birth,
                        model.profile_path,
                        model.local_photo,
                        model.popularity,
                        1 if model.is_favorite else 0,
                        tags_json,
                        now,
                        now,
                    ),
                )
                model.id = cur.lastrowid
                model.created_at = now
                model.updated_at = now
                model.revision = 1  # column DEFAULT; explicit here for the returned model

        return model

    _CODEBOOK_FIELDS = (
        "code",
        "tmdb_id",
        "imdb_id",
        "known_for",
        "biography",
        "birthday",
        "place_of_birth",
        "profile_path",
        "local_photo",
        "popularity",
    )

    def apply_codebook_entry(self, name: str, data: Dict[str, Any]) -> ActressModel:
        """Upsert one Codebook entry, changing only the fields it carries.

        The Codebook holds a subset of the database columns, so a plain
        :meth:`upsert` of an entry would clear everything it omits —
        biography, birthday, place of birth, popularity, the favourite
        flag, tags, downloaded photo.  This keeps those and fills in only
        what the entry actually provides.
        """
        model = None
        row = self.db.fetchone(
            "SELECT * FROM actresses WHERE canonical_name = ? COLLATE NOCASE",
            (name.strip(),),
        )
        if row:
            model = self._row_to_model(row)

        tmdb_id = data.get("tmdb_id")
        if model is None and tmdb_id:
            # The same person may already be recorded under another spelling.
            model = self.get_by_tmdb_id(int(tmdb_id))
        if model is None:
            model = self.get_by_name(name)
        if model is None:
            model = ActressModel(canonical_name=name.strip(), code=str(data.get("code") or ""))

        if tmdb_id and model.id and model.tmdb_id != int(tmdb_id):
            holder = self.get_by_tmdb_id(int(tmdb_id))
            if holder is not None and holder.id != model.id:
                model = holder  # never create a second row for one TMDB person

        for key in self._CODEBOOK_FIELDS:
            value = data.get(key)
            if value is not None:
                setattr(model, key, value)

        if "aliases" in data:
            aliases: List[str] = []
            for alias in data.get("aliases") or []:
                text = str(alias).strip()
                if text and text.casefold() not in {a.casefold() for a in aliases}:
                    aliases.append(text)
            model.aliases = aliases
        if "is_favorite" in data:
            model.is_favorite = bool(data["is_favorite"])
        if "tags" in data:
            model.tags = [str(tag) for tag in data.get("tags") or []]

        return self.upsert(model)

    #: Fields Phase 6's ``codebook.edit`` may write. The control-plane op
    #: maps the agent-facing names (name/code/aliases plus the GUI-carried
    #: tmdb_id/profile_path/tags/is_favorite, plus the enrichment-owned
    #: biography/birthday/place_of_birth/local_photo/popularity/known_for)
    #: onto these columns; the allowlist here is defense in depth — no
    #: other column can be smuggled through the checked path.
    _EDITABLE_COLUMNS = frozenset(
        {
            "canonical_name",
            "code",
            "aliases_json",
            "tmdb_id",
            "profile_path",
            "tags_json",
            "is_favorite",
            "biography",
            "birthday",
            "place_of_birth",
            "local_photo",
            "popularity",
            "known_for",
        }
    )

    def update_checked(
        self,
        actress_id: int,
        expected_revision: int,
        updates: Dict[str, Any],
    ) -> ActressModel:
        """Compare-then-write: the single choke point for revision-checked codebook edits.

        Applies ``updates`` (keys from :attr:`_EDITABLE_COLUMNS`) in ONE
        statement — ``UPDATE ... WHERE id = ? AND revision = ?`` — so the
        compare and the write are atomic and the revision bump
        (``revision = revision + 1``) is evaluated at write time. Returns the
        post-write model. On a revision mismatch raises
        :class:`StaleRevisionError` carrying the CURRENT entry for a retry.
        Callers must have resolved the entry first (missing id -> the re-read
        finds nothing and the error carries ``current=None``).
        """
        unknown = set(updates) - self._EDITABLE_COLUMNS
        if unknown:
            raise ValueError(f"codebook.edit cannot write columns: {sorted(unknown)}")
        if not updates:
            raise ValueError("codebook.edit with no fields to change")
        if not isinstance(expected_revision, int) or isinstance(expected_revision, bool):
            raise ValueError(f"expected_revision must be an integer, got {expected_revision!r}")

        set_clause = ", ".join(f"{col} = ?" for col in updates)
        values = [updates[col] for col in updates]
        now = time.strftime("%Y-%m-%dT%H:%M:%S")
        with self.db.transaction() as conn:
            cur = conn.execute(
                f"UPDATE actresses SET {set_clause}, updated_at = ?, revision = revision + 1"
                " WHERE id = ? AND revision = ?",
                (*values, now, actress_id, expected_revision),
            )
            if cur.rowcount == 0:
                row = conn.execute("SELECT * FROM actresses WHERE id = ?", (actress_id,)).fetchone()
                raise StaleRevisionError(self._row_to_model(row) if row else None)
            row = conn.execute("SELECT * FROM actresses WHERE id = ?", (actress_id,)).fetchone()
        return self._row_to_model(row)

    def undo_checked(
        self,
        actress_id: int,
        expected_revision: int,
        updates: Dict[str, Any],
        restore_revision: int,
    ) -> ActressModel:
        """Compare-then-write for Phase 7's undo: the inverse path.

        Like :meth:`update_checked` — one atomic statement, ``UPDATE ... WHERE
        id = ? AND revision = ?`` — but restores an EXPLICIT revision token
        instead of bumping: undoing edit E (``revision_before`` = B,
        ``revision_after`` = A) applies E's inverse with ``expected_revision``
        = A and lands the entry back at B — values and token. That is what
        makes undo a stack per record: after the newer edit is undone, the
        older edit's expected token matches again, so it can be undone next.

        Returns the post-write model. On a revision mismatch raises
        :class:`StaleRevisionError` carrying the CURRENT entry — the caller
        turns it into the out-of-order error naming the newer edit id.
        """
        unknown = set(updates) - self._EDITABLE_COLUMNS
        if unknown:
            raise ValueError(f"codebook undo cannot write columns: {sorted(unknown)}")
        if not updates:
            raise ValueError("codebook undo with no fields to change")
        for label, token in (("expected_revision", expected_revision), ("restore_revision", restore_revision)):
            if not isinstance(token, int) or isinstance(token, bool):
                raise ValueError(f"{label} must be an integer, got {token!r}")

        set_clause = ", ".join(f"{col} = ?" for col in updates)
        values = [updates[col] for col in updates]
        now = time.strftime("%Y-%m-%dT%H:%M:%S")
        with self.db.transaction() as conn:
            cur = conn.execute(
                f"UPDATE actresses SET {set_clause}, updated_at = ?, revision = ? WHERE id = ? AND revision = ?",
                (*values, now, restore_revision, actress_id, expected_revision),
            )
            if cur.rowcount == 0:
                row = conn.execute("SELECT * FROM actresses WHERE id = ?", (actress_id,)).fetchone()
                raise StaleRevisionError(self._row_to_model(row) if row else None)
            row = conn.execute("SELECT * FROM actresses WHERE id = ?", (actress_id,)).fetchone()
        return self._row_to_model(row)

    def delete(self, identifier: Union[int, str]) -> bool:
        """Deletes an actress by primary key ID or canonical name."""
        with self.db.transaction() as conn:
            cur = conn.cursor()
            if isinstance(identifier, int):
                cur.execute("DELETE FROM actresses WHERE id = ?", (identifier,))
            else:
                cur.execute("DELETE FROM actresses WHERE canonical_name = ? COLLATE NOCASE", (identifier,))
            return cur.rowcount > 0

    def toggle_favorite(self, identifier: Union[int, str]) -> bool:
        """Toggles the favorite flag of an actress, returning the new state.

        Implemented via :meth:`upsert` — not a direct UPDATE — so the
        revision bump stays in exactly one place (this is a writer too).
        """
        if isinstance(identifier, int):
            model = self.get_by_id(identifier)
        else:
            model = self.get_by_name(identifier)
        if model is None:
            return False
        model.is_favorite = not model.is_favorite
        self.upsert(model)
        return model.is_favorite

    def as_codebook_dict(self) -> Dict[str, Dict[str, Any]]:
        """
        DB->dict projection of the actress table for the UI working set.
        Key is canonical_name, value is dict of attributes.
        """
        all_actresses = self.get_all(order_by="canonical_name")
        result: Dict[str, Dict[str, Any]] = {}
        for a in all_actresses:
            entry: Dict[str, Any] = {
                "code": a.code,
                "aliases": a.aliases,
            }
            if a.tmdb_id is not None:
                entry["tmdb_id"] = a.tmdb_id
            if a.profile_path:
                entry["profile_path"] = a.profile_path
            if a.local_photo:
                entry["local_photo"] = a.local_photo
            if a.known_for:
                entry["known_for"] = a.known_for
            if a.is_favorite:
                entry["is_favorite"] = True
            if a.tags:
                entry["tags"] = a.tags
            result[a.canonical_name] = entry
        return result
