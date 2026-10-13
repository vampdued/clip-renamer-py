"""tmdb.py — TMDB integration for Clip Renamer.

Three jobs, kept separate:
 1. Token storage: the user's TMDB Read Access Token lives in the OS
    keyring (service ``clip-renamer``, account ``tmdb``) — never in files.
 2. API client: person search + person details over HTTPS with Bearer auth.
 3. Local cache: a SQLite database (``tmdb_cache.db``) holding the FULL
    record of every actress the user selects — tmdb_id, name, aliases,
    photo, known-for, biography, birthday, place of birth, popularity.
    Cache is consulted before the network, so identified actresses keep
    working offline. Only actresses the user explicitly selects are cached.

Photos are downloaded to ``tmdb_photos/`` on select so they stay visible
offline.
"""
from __future__ import annotations

import json
import os
import re
import sqlite3
import time
from typing import Any, Dict, List, Optional

try:
    import requests
except Exception:  # requests not installed — network ops raise TmdbError
    requests = None

try:
    import keyring
except Exception:  # keyring missing/broken — token ops degrade gracefully
    keyring = None

SERVICE_NAME = "clip-renamer"
ACCOUNT_NAME = "tmdb"

API_BASE = "https://api.themoviedb.org/3"
IMAGE_BASE = "https://image.tmdb.org/t/p/w185"

CACHE_DB = "tmdb_cache.db"
PHOTO_DIR = "tmdb_photos"

_REQUEST_TIMEOUT = 12


class TmdbError(Exception):
    """Anything that stops a TMDB operation (network, API, keyring)."""


class TmdbAuthError(TmdbError):
    """The token was rejected (HTTP 401) — it needs replacing."""


class TmdbNetworkError(TmdbError):
    """TMDB could not be reached (including a request timeout)."""


# ---------------------------------------------------------------- token ---

def _read_token_strict() -> Optional[str]:
    """Read the token while preserving keyring failures for callers that save.

    ``get_token`` deliberately remains a best-effort offline read.  Save and
    clear operations, however, need to distinguish an empty keyring from a
    backend that failed, so they use this strict helper instead.
    """
    if keyring is None:
        raise TmdbError("OS keyring is not available on this machine.")
    try:
        return keyring.get_password(SERVICE_NAME, ACCOUNT_NAME) or None
    except Exception:
        # Do not include backend exception text: some keyring implementations
        # can include account or credential material in their messages.
        raise TmdbError("Could not read the TMDB token from the OS keyring.") \
            from None

def get_token() -> Optional[str]:
    """Read the TMDB Read Access Token from the OS keyring.

    Never raises: no backend / no keyring / any error simply means
    "no token", so the app keeps working offline on the local cache.
    Only ``set_token`` raises, because a failed *save* must be visible.
    """
    if keyring is None:
        return None
    try:
        return keyring.get_password(SERVICE_NAME, ACCOUNT_NAME) or None
    except Exception:
        return None


def set_token(token: str) -> None:
    """Store the TMDB Read Access Token in the OS keyring."""
    value = (token or "").strip()
    if not value:
        raise TmdbError("TMDB token cannot be empty.")
    if keyring is None:
        raise TmdbError("OS keyring is not available on this machine.")
    try:
        keyring.set_password(SERVICE_NAME, ACCOUNT_NAME, value)
    except Exception:
        raise TmdbError("Could not save the TMDB token to the OS keyring.") \
            from None
    try:
        stored = _read_token_strict()
    except TmdbError:
        raise TmdbError("Token was saved but could not be verified in the OS keyring.") \
            from None
    if stored != value:
        raise TmdbError("Token was saved but could not be verified in the OS keyring.")


def clear_token() -> None:
    """Remove the token and verify that the keyring no longer returns one.

    Deleting an already-empty keyring is treated as success.  A backend error
    is only ignored when the follow-up read confirms that no token remains.
    """
    if keyring is None:
        return
    try:
        keyring.delete_password(SERVICE_NAME, ACCOUNT_NAME)
    except Exception:
        try:
            if _read_token_strict() is not None:
                raise TmdbError("Could not clear the TMDB token from the OS keyring.")
        except TmdbError as exc:
            if str(exc) == "Could not clear the TMDB token from the OS keyring.":
                raise
            raise TmdbError("Could not verify clearing the TMDB token.") from None
        return
    try:
        if _read_token_strict() is not None:
            raise TmdbError("Could not clear the TMDB token from the OS keyring.")
    except TmdbError:
        raise TmdbError("Could not verify clearing the TMDB token.") from None


def has_token() -> bool:
    return bool(get_token())


# ------------------------------------------------------------- API urls ---

def search_url() -> str:
    return f"{API_BASE}/search/person"


def authentication_url() -> str:
    """TMDB endpoint used to validate a v4 Read Access Token."""
    return f"{API_BASE}/authentication"


def details_url(tmdb_id: int) -> str:
    return f"{API_BASE}/person/{int(tmdb_id)}"


def photo_url(profile_path: Optional[str]) -> Optional[str]:
    if not profile_path:
        return None
    return f"{IMAGE_BASE}{profile_path}"


def _headers(token: str) -> Dict[str, str]:
    return {"Authorization": f"Bearer {token}", "Accept": "application/json"}


def _request_json(url: str, token: str, params: Dict[str, Any],
                  timeout: Optional[float] = None) -> Dict[str, Any]:
    if requests is None:
        raise TmdbError("The 'requests' package is not installed "
                        "(pip install -r requirements.txt).")
    try:
        resp = requests.get(url, headers=_headers(token), params=params,
                            timeout=timeout or _REQUEST_TIMEOUT)
    except requests.RequestException:
        raise TmdbNetworkError("Network error talking to TMDB.") from None
    if resp.status_code == 401:
        raise TmdbAuthError(
            "TMDB rejected the token (401). Paste a fresh Read Access "
            "Token in Settings → TMDB API Token.")
    if resp.status_code != 200:
        raise TmdbError(f"TMDB API error ({resp.status_code}).")
    try:
        return resp.json()
    except ValueError:
        raise TmdbError("TMDB returned an invalid response.") from None


def verify_token(token: str, timeout: Optional[float] = None) -> Dict[str, Any]:
    """Validate a TMDB v4 Read Access Token without storing it.

    TMDB's authenticated ``/3/authentication`` endpoint accepts the token in
    the Bearer header.  The returned payload is intentionally passed through
    for callers that need it, but the token itself is never logged or echoed.
    """
    value = (token or "").strip()
    if not value:
        raise TmdbError("TMDB token cannot be empty.")
    bounded_timeout = _REQUEST_TIMEOUT if timeout is None else max(
        0.1, min(float(timeout), float(_REQUEST_TIMEOUT)))
    return _request_json(authentication_url(), value, {}, bounded_timeout)


# A descriptive alias for UI and integration callers.
check_token = verify_token


def search_person(query: str, token: Optional[str] = None,
                  page: int = 1) -> List[Dict[str, Any]]:
    """Search TMDB people. Returns the raw ``results`` list (may be empty)."""
    token = token or get_token()
    if not token:
        raise TmdbError("TMDB token not set — add it in Settings → TMDB API Token.")
    data = _request_json(search_url(), token,
                         {"query": query, "page": page, "include_adult": "false"})
    return data.get("results", []) or []


def get_person_details(tmdb_id: int,
                       token: Optional[str] = None) -> Dict[str, Any]:
    """Full person record from TMDB (biography, aliases, birthday, …)."""
    token = token or get_token()
    if not token:
        raise TmdbError("TMDB token not set — add it in Settings → TMDB API Token.")
    return _request_json(details_url(tmdb_id), token, {})


# ----------------------------------------------------------- query helpers ---

RE_TMDB_PERSON_URL = re.compile(
    r"(?:https?://)?(?:www\.)?themoviedb\.org/person/(\d+)(?:-[^/\s?]*)?",
    re.IGNORECASE
)
RE_TMDB_ID_CODE = re.compile(
    r"^(?:TMDB[:\s-]*)?(\d+)$",
    re.IGNORECASE
)


def parse_search_query(raw_query: str) -> Dict[str, Any]:
    """Parse a search query into an ID lookup or plain text search."""
    q = (raw_query or "").strip()
    if not q:
        return {"type": "empty", "value": ""}
    url_m = RE_TMDB_PERSON_URL.search(q)
    if url_m:
        return {"type": "id", "value": int(url_m.group(1))}
    id_m = RE_TMDB_ID_CODE.match(q)
    if id_m:
        return {"type": "id", "value": int(id_m.group(1))}
    return {"type": "name", "value": q}


def split_search_input(raw_input: str) -> List[str]:
    """Split comma or newline delimited queries into cleaned string tokens."""
    if not raw_input:
        return []
    items = re.split(r"[\r\n,]+", raw_input)
    seen = set()
    res = []
    for item in items:
        cleaned = item.strip()
        if cleaned and cleaned.lower() not in seen:
            seen.add(cleaned.lower())
            res.append(cleaned)
    return res


def search_or_lookup_person(query: str, token: Optional[str] = None,
                            female_only: bool = True) -> List[Dict[str, Any]]:
    """Resolve a single query (URL, ID, or name) into standardized result dicts."""
    parsed = parse_search_query(query)
    if parsed["type"] == "empty":
        return []

    token = token or get_token()
    if not token:
        raise TmdbError("TMDB token not set — add it in Settings → TMDB API Token.")

    if parsed["type"] == "id":
        tid = parsed["value"]
        try:
            details = get_person_details(tid, token)
        except Exception:
            return []
        gender = details.get("gender", 0)
        if female_only and gender not in (1, 0, None):
            return []
        return [{
            "name": details.get("name") or "",
            "tmdb_id": int(details.get("id", tid)),
            "gender": gender,
            "profile_path": details.get("profile_path"),
            "known_for": details.get("known_for_department") or "",
            "birthday": details.get("birthday") or "",
            "place_of_birth": details.get("place_of_birth") or "",
            "biography": details.get("biography") or "",
            "aliases": details.get("also_known_as") or [],
            "source": "tmdb_direct",
            "raw_details": details,
        }]
    else:
        # Search by name
        raw_list = search_person(parsed["value"], token)
        results = []
        for person in raw_list:
            gender = person.get("gender", 0)
            if female_only and gender not in (1, 0, None):
                continue
            try:
                tid = int(person.get("id"))
            except (TypeError, ValueError):
                continue
            results.append({
                "name": person.get("name") or "",
                "tmdb_id": tid,
                "gender": gender,
                "profile_path": person.get("profile_path"),
                "known_for": known_for_titles(person),
                "source": "tmdb_search",
            })
        return results


# ---------------------------------------------------------------- photo ---

def download_photo(profile_path: Optional[str],
                   photo_dir: str = PHOTO_DIR,
                   tmdb_id: Optional[int] = None) -> Optional[str]:
    """Download a profile photo; returns the local path, or None on failure.

    Never raises — a missing photo must not break identification.
    """
    url = photo_url(profile_path)
    if not url or requests is None:
        return None
    try:
        os.makedirs(photo_dir, exist_ok=True)
    except OSError:
        return None
    fname = f"tmdb_{tmdb_id}.jpg" if tmdb_id else \
        f"tmdb_{abs(hash(profile_path)) % 10**8}.jpg"
    dest = os.path.join(photo_dir, fname)
    if os.path.exists(dest) and os.path.getsize(dest) > 0:
        return dest
    try:
        resp = requests.get(url, timeout=_REQUEST_TIMEOUT)
        if resp.status_code != 200 or not resp.content:
            return None
        with open(dest, "wb") as fh:
            fh.write(resp.content)
        return dest
    except (requests.RequestException, OSError):
        return None


# ----------------------------------------------------------------- cache ---

_SCHEMA = """
CREATE TABLE IF NOT EXISTS tmdb_person (
    tmdb_id        INTEGER PRIMARY KEY,
    name           TEXT NOT NULL,
    aliases        TEXT NOT NULL DEFAULT '[]',
    profile_path   TEXT,
    local_photo    TEXT,
    known_for      TEXT,
    biography      TEXT,
    birthday       TEXT,
    place_of_birth TEXT,
    popularity     REAL,
    fetched_at     TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_tmdb_person_name ON tmdb_person(name);
"""


def person_record(tmdb_id: int, name: str,
                  aliases: Optional[List[str]] = None,
                  profile_path: Optional[str] = None,
                  local_photo: Optional[str] = None,
                  known_for: Optional[str] = None,
                  biography: Optional[str] = None,
                  birthday: Optional[str] = None,
                  place_of_birth: Optional[str] = None,
                  popularity: Optional[float] = None) -> Dict[str, Any]:
    """Build the canonical full person record stored in the cache."""
    return {
        "tmdb_id": int(tmdb_id),
        "name": name,
        "aliases": aliases or [],
        "profile_path": profile_path,
        "local_photo": local_photo,
        "known_for": known_for,
        "biography": biography,
        "birthday": birthday,
        "place_of_birth": place_of_birth,
        "popularity": popularity,
        "fetched_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
    }


def person_from_details(details: Dict[str, Any],
                        known_for: Optional[str] = None,
                        local_photo: Optional[str] = None) -> Dict[str, Any]:
    """Assemble a full record from a TMDB person-details payload."""
    aliases = [a for a in (details.get("also_known_as") or []) if a]
    if details.get("name") and details["name"] not in aliases:
        aliases.append(details["name"])
    return person_record(
        tmdb_id=details.get("id"),
        name=details.get("name") or "",
        aliases=aliases,
        profile_path=details.get("profile_path"),
        local_photo=local_photo,
        known_for=known_for,
        biography=details.get("biography"),
        birthday=details.get("birthday"),
        place_of_birth=details.get("place_of_birth"),
        popularity=details.get("popularity"),
    )


def known_for_titles(result: Dict[str, Any]) -> str:
    """'Movie A, Show B' from a search/person result's known_for list."""
    titles = []
    for item in (result.get("known_for") or []):
        title = item.get("title") or item.get("name")
        if title and title not in titles:
            titles.append(title)
    return ", ".join(titles[:3])


class TmdbCache:
    """SQLite cache of TMDB person records. Name/alias lookup is
    case-insensitive so the filename resolver finds cached actresses
    without touching the network."""

    def __init__(self, db_path: str = CACHE_DB):
        self.db_path = db_path
        self._conn = sqlite3.connect(db_path)
        self._conn.row_factory = sqlite3.Row
        self._conn.executescript(_SCHEMA)
        self._conn.commit()

    # -- reads ------------------------------------------------------
    def _row_to_record(self, row: sqlite3.Row) -> Dict[str, Any]:
        rec = dict(row)
        try:
            rec["aliases"] = json.loads(rec.get("aliases") or "[]")
        except ValueError:
            rec["aliases"] = []
        return rec

    def find_by_id(self, tmdb_id: int) -> Optional[Dict[str, Any]]:
        cur = self._conn.execute(
            "SELECT * FROM tmdb_person WHERE tmdb_id = ?", (int(tmdb_id),))
        row = cur.fetchone()
        return self._row_to_record(row) if row else None

    def find_by_name(self, name: str) -> Optional[Dict[str, Any]]:
        """Exact name-or-alias match (case-insensitive). Used by the
        filename resolver: cache hit → ``TMDB<id>``."""
        want = (name or "").strip().lower()
        if not want:
            return None
        for rec in self.all_records():
            if rec["name"].lower() == want:
                return rec
            if any(a.lower() == want for a in rec["aliases"]):
                return rec
        return None

    def search_prefix(self, prefix: str, limit: int = 8) -> List[Dict[str, Any]]:
        """Prefix matches for the as-you-type dropdown (name or alias)."""
        p = (prefix or "").strip().lower()
        if len(p) < 2:
            return []
        hits: List[Dict[str, Any]] = []
        for rec in self.all_records():
            if rec["name"].lower().startswith(p) or \
                    any(a.lower().startswith(p) for a in rec["aliases"]):
                hits.append(rec)
                if len(hits) >= limit:
                    break
        return hits

    def all_records(self) -> List[Dict[str, Any]]:
        cur = self._conn.execute(
            "SELECT * FROM tmdb_person ORDER BY name COLLATE NOCASE")
        return [self._row_to_record(r) for r in cur.fetchall()]

    # -- writes -----------------------------------------------------
    def save(self, person: Dict[str, Any]) -> None:
        """Insert or replace the full person record."""
        self._conn.execute(
            """INSERT INTO tmdb_person
               (tmdb_id, name, aliases, profile_path, local_photo, known_for,
                biography, birthday, place_of_birth, popularity, fetched_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(tmdb_id) DO UPDATE SET
                 name=excluded.name, aliases=excluded.aliases,
                 profile_path=excluded.profile_path,
                 local_photo=COALESCE(excluded.local_photo, tmdb_person.local_photo),
                 known_for=excluded.known_for, biography=excluded.biography,
                 birthday=excluded.birthday,
                 place_of_birth=excluded.place_of_birth,
                 popularity=excluded.popularity, fetched_at=excluded.fetched_at""",
            (int(person["tmdb_id"]), person.get("name") or "",
             json.dumps(person.get("aliases") or []),
             person.get("profile_path"), person.get("local_photo"),
             person.get("known_for"), person.get("biography"),
             person.get("birthday"), person.get("place_of_birth"),
             person.get("popularity"), person.get("fetched_at")
             or time.strftime("%Y-%m-%dT%H:%M:%S")))
        self._conn.commit()

    def close(self) -> None:
        try:
            self._conn.close()
        except Exception:
            pass
