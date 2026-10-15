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
import threading
import time
from typing import Any, Dict, List, Optional, Set

try:
    import requests
    from requests.adapters import HTTPAdapter
    from urllib3.util import Retry
except Exception:  # requests not installed — network ops raise TmdbError
    requests = None
    HTTPAdapter = None
    Retry = None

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


def get_proxy_url(settings_path: str = "settings.json") -> Optional[str]:
    """Read configured Cloudflare Worker proxy URL from settings file."""
    if not os.path.exists(settings_path):
        return None
    try:
        with open(settings_path, "r", encoding="utf-8") as f:
            data = json.load(f)
            url = (data.get("tmdb_proxy_url") or "").strip().rstrip("/")
            return url or None
    except Exception:
        return None


def set_proxy_url(url: Optional[str], settings_path: str = "settings.json") -> None:
    """Save Cloudflare Worker proxy URL to settings file."""
    data = {}
    if os.path.exists(settings_path):
        try:
            with open(settings_path, "r", encoding="utf-8") as f:
                data = json.load(f)
        except Exception:
            data = {}
    cleaned = (url or "").strip().rstrip("/")
    if cleaned:
        data["tmdb_proxy_url"] = cleaned
    else:
        data.pop("tmdb_proxy_url", None)
    try:
        with open(settings_path, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)
    except Exception as exc:
        print(f"Warning: could not save tmdb_proxy_url: {exc}")


def verify_worker(url: str, timeout: Optional[float] = None) -> Dict[str, Any]:
    """Check health and connectivity of a Cloudflare Worker proxy endpoint."""
    cleaned = (url or "").strip().rstrip("/")
    if not cleaned:
        raise TmdbError("Worker URL cannot be empty.")
    if not cleaned.startswith(("http://", "https://")):
        cleaned = f"https://{cleaned}"
    target = f"{cleaned}/health"
    try:
        resp = _http_get(target, timeout=timeout or _REQUEST_TIMEOUT)
        if resp.status_code != 200:
            raise TmdbError(f"Worker returned status {resp.status_code}")
        data = resp.json()
        return data
    except requests.RequestException:
        raise TmdbNetworkError("Could not reach Cloudflare Worker.") from None
    except Exception as exc:
        raise TmdbError(f"Invalid response from Worker: {exc}") from None


def has_token() -> bool:
    return bool(get_token() or get_proxy_url())


# ------------------------------------------------------------- API urls ---

def search_url() -> str:
    proxy = get_proxy_url()
    if proxy:
        return f"{proxy}/api/search"
    return f"{API_BASE}/search/person"


def authentication_url() -> str:
    """TMDB endpoint used to validate a v4 Read Access Token."""
    return f"{API_BASE}/authentication"


def details_url(tmdb_id: int) -> str:
    proxy = get_proxy_url()
    if proxy:
        return f"{proxy}/api/person/{int(tmdb_id)}"
    return f"{API_BASE}/person/{int(tmdb_id)}"


def photo_url(profile_path: Optional[str]) -> Optional[str]:
    if not profile_path:
        return None
    proxy = get_proxy_url()
    if proxy:
        clean_path = profile_path.lstrip("/")
        return f"{proxy}/image/w185/{clean_path}"
    return f"{IMAGE_BASE}{profile_path}"


_SESSION: Optional[Any] = None
_ORIGINAL_REQUESTS_GET = getattr(requests, "get", None) if requests else None


def _get_session() -> Any:
    global _SESSION
    if _SESSION is None and requests is not None:
        _SESSION = requests.Session()
        if HTTPAdapter is not None and Retry is not None:
            retries = Retry(
                total=3,
                backoff_factor=0.3,
                status_forcelist=[429, 500, 502, 503, 504],
                raise_on_status=False,
            )
            adapter = HTTPAdapter(max_retries=retries)
            _SESSION.mount("https://", adapter)
            _SESSION.mount("http://", adapter)
        _SESSION.headers.update({
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/124.0.0.0 Safari/537.36 ClipRenamer/1.0"
            )
        })
    return _SESSION


def _http_get(url: str, **kwargs) -> Any:
    if requests is None:
        raise TmdbError("The 'requests' package is not installed "
                        "(pip install -r requirements.txt).")
    if _ORIGINAL_REQUESTS_GET is not None and requests.get != _ORIGINAL_REQUESTS_GET:
        return requests.get(url, **kwargs)
    session = _get_session()
    if session is not None:
        return session.get(url, **kwargs)
    return requests.get(url, **kwargs)


def _headers(token: Optional[str] = None) -> Dict[str, str]:
    headers = {"Accept": "application/json"}
    t = (token or "").strip()
    if t:
        headers["Authorization"] = f"Bearer {t}"
    return headers


def _request_json(url: str, token: str, params: Dict[str, Any],
                  timeout: Optional[float] = None) -> Dict[str, Any]:
    if requests is None:
        raise TmdbError("The 'requests' package is not installed "
                        "(pip install -r requirements.txt).")
    try:
        resp = _http_get(url, headers=_headers(token), params=params,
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
    proxy = get_proxy_url()
    if not token and not proxy:
        raise TmdbError("TMDB token or Worker URL not set — add it in Settings → TMDB API Token.")
    data = _request_json(search_url(), token or "",
                         {"query": query, "q": query, "page": page, "include_adult": "false"})
    return data.get("results", []) or []


def get_person_details(tmdb_id: int,
                       token: Optional[str] = None) -> Dict[str, Any]:
    """Full person record from TMDB (biography, aliases, birthday, …)."""
    token = token or get_token()
    proxy = get_proxy_url()
    if not token and not proxy:
        raise TmdbError("TMDB token or Worker URL not set — add it in Settings → TMDB API Token.")
    return _request_json(details_url(tmdb_id), token or "", {})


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


INDIAN_LANGUAGES = {
    "hi",  # Hindi / Bollywood
    "te",  # Telugu / Tollywood
    "ta",  # Tamil / Kollywood
    "ml",  # Malayalam / Mollywood
    "kn",  # Kannada / Sandalwood
    "mr",  # Marathi
    "bn",  # Bengali
    "pa",  # Punjabi
    "gu",  # Gujarati
    "or",  # Odia
    "ur",  # Urdu
    "as",  # Assamese
}


def is_indian_person(person: Dict[str, Any]) -> bool:
    """Determine if a TMDB person/result dict indicates Indian cinema or heritage."""
    if not person or not isinstance(person, dict):
        return False

    if person.get("is_indian"):
        return True

    pob = (person.get("place_of_birth") or "").casefold()
    if "india" in pob:
        return True

    raw = person.get("raw_details")
    if isinstance(raw, dict):
        raw_pob = (raw.get("place_of_birth") or "").casefold()
        if "india" in raw_pob:
            return True

    kf_items = person.get("known_for_items")
    if not kf_items:
        candidate_kf = person.get("known_for")
        if isinstance(candidate_kf, list):
            kf_items = candidate_kf
        elif isinstance(raw, dict) and isinstance(raw.get("known_for"), list):
            kf_items = raw.get("known_for")

    if isinstance(kf_items, list):
        for item in kf_items:
            if not isinstance(item, dict):
                continue
            lang = (item.get("original_language") or "").lower()
            if lang in INDIAN_LANGUAGES:
                return True
            countries = item.get("origin_country") or []
            if isinstance(countries, list) and "IN" in countries:
                return True

    return False


def find_alias_expansions(
    query: str,
    existing_heroines: Optional[Dict[str, Dict[str, Any]]] = None,
) -> List[str]:
    """Find canonical actress names matching a single query or alias in local database.

    For example, 'samantha' matches 'Samantha Ruth Prabhu'.
    """
    q = (query or "").strip().casefold()
    if not q or len(q) < 2:
        return []

    db = existing_heroines
    if db is None:
        code_file = "heroine_codes.json"
        if os.path.exists(code_file):
            try:
                with open(code_file, "r", encoding="utf-8") as f:
                    raw_data = json.load(f)
                    if isinstance(raw_data, dict):
                        db = raw_data
            except Exception:
                db = {}
        else:
            db = {}

    matched: List[str] = []
    for name, data in db.items():
        if not isinstance(data, dict):
            continue
        name_cf = name.casefold()

        # 1. Exact canonical name match
        if name_cf == q:
            if name not in matched:
                matched.append(name)
            continue

        # 2. Exact alias match
        aliases = [str(a).strip().casefold() for a in data.get("aliases", []) if a]
        if q in aliases:
            if name not in matched:
                matched.append(name)
            continue

        # 3. Token / first name match (e.g. 'samantha' -> 'Samantha Ruth Prabhu')
        tokens = [tok for tok in re.split(r"\s+", name_cf) if tok]
        if tokens and tokens[0] == q:
            if name not in matched:
                matched.append(name)

    return matched


def search_or_lookup_person(
    query: str,
    token: Optional[str] = None,
    female_only: bool = True,
    indian_preference: bool = False,
    existing_heroines: Optional[Dict[str, Dict[str, Any]]] = None,
) -> List[Dict[str, Any]]:
    """Resolve a single query (URL, ID, or name) into standardized result dicts.

    When ``indian_preference`` is True, resolves single-name mononyms against local
    heroine aliases (e.g. 'samantha' -> 'Samantha Ruth Prabhu'), queries TMDB across
    multiple pages, and boosts Indian cinema candidates to the top.
    """
    parsed = parse_search_query(query)
    if parsed["type"] == "empty":
        return []

    token = token or get_token()
    proxy = get_proxy_url()
    if not token and not proxy:
        raise TmdbError("TMDB token or Worker URL not set — add it in Settings → TMDB API Token.")

    if parsed["type"] == "id":
        tid = parsed["value"]
        try:
            details = get_person_details(tid, token)
        except Exception:
            return []
        gender = details.get("gender", 0)
        if female_only and gender not in (1, 0, None):
            return []
        is_ind = is_indian_person(details)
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
            "is_indian": is_ind,
            "raw_details": details,
        }]
    else:
        # Search by name
        name_query = str(parsed["value"]).strip()
        queries_to_run = [name_query]
        alias_matches: Set[str] = set()

        if indian_preference:
            expansions = find_alias_expansions(name_query, existing_heroines)
            for exp in expansions:
                alias_matches.add(exp.casefold())
                if exp.casefold() != name_query.casefold() and exp not in queries_to_run:
                    queries_to_run.insert(0, exp)

        raw_candidates: List[Dict[str, Any]] = []
        seen_ids: Set[int] = set()

        for q_text in queries_to_run:
            pages = [1, 2] if (indian_preference and q_text == name_query) else [1]
            for pg in pages:
                try:
                    page_results = search_person(q_text, token, page=pg)
                except Exception:
                    page_results = []
                if not page_results:
                    break
                for person in page_results:
                    try:
                        tid = int(person.get("id"))
                    except (TypeError, ValueError):
                        continue
                    if tid in seen_ids:
                        continue
                    seen_ids.add(tid)
                    raw_candidates.append(person)
                if len(page_results) < 20:
                    break

        results = []
        for person in raw_candidates:
            gender = person.get("gender", 0)
            if female_only and gender not in (1, 0, None):
                continue
            try:
                tid = int(person.get("id"))
            except (TypeError, ValueError):
                continue

            p_name = person.get("name") or ""
            is_ind = is_indian_person(person)
            is_alias_match = p_name.casefold() in alias_matches

            if is_alias_match:
                is_ind = True

            results.append({
                "name": p_name,
                "tmdb_id": tid,
                "gender": gender,
                "profile_path": person.get("profile_path"),
                "known_for": known_for_titles(person),
                "known_for_items": person.get("known_for") or [],
                "source": "tmdb_search",
                "is_indian": is_ind,
                "is_alias_match": is_alias_match,
                "popularity": float(person.get("popularity") or 0.0),
            })

        if indian_preference:
            def _rank_key(item: Dict[str, Any]):
                score = 0
                if item.get("is_alias_match"):
                    score = 2
                elif item.get("is_indian"):
                    score = 1
                return (-score, -item.get("popularity", 0.0))

            results.sort(key=_rank_key)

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
        resp = _http_get(url, timeout=_REQUEST_TIMEOUT)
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
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(db_path, check_same_thread=False, timeout=30.0)
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            try:
                self._conn.execute("PRAGMA journal_mode=WAL;")
            except Exception:
                pass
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
        with self._lock:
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
        with self._lock:
            cur = self._conn.execute(
                "SELECT * FROM tmdb_person ORDER BY name COLLATE NOCASE")
            return [self._row_to_record(r) for r in cur.fetchall()]

    # -- writes -----------------------------------------------------
    def save(self, person: Dict[str, Any]) -> None:
        """Insert or replace the full person record."""
        with self._lock:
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
        with self._lock:
            try:
                self._conn.close()
            except Exception:
                pass


# ------------------------------------------------------------- deep client ---

class TmdbClient:
    """Cohesive facade encapsulating TMDB credentials, Cloudflare Worker proxy,
    SQLite cache, photo storage, network querying, and one-call actress enrichment.
    """

    def __init__(
        self,
        db_path: str = CACHE_DB,
        photo_dir: str = PHOTO_DIR,
        settings_path: str = "settings.json",
        proxy_url: Optional[str] = None,
        cache: Optional[TmdbCache] = None,
    ):
        self.db_path = db_path
        self.photo_dir = photo_dir
        self.settings_path = settings_path
        self._explicit_proxy_url = proxy_url
        if cache is not None:
            self.cache: Optional[TmdbCache] = cache
        else:
            try:
                self.cache = TmdbCache(db_path)
            except Exception:
                self.cache = None

    # -- credentials & proxy --
    def get_token(self) -> Optional[str]:
        return get_token()

    def set_token(self, token: str) -> None:
        set_token(token)

    def clear_token(self) -> None:
        clear_token()

    def get_proxy_url(self) -> Optional[str]:
        if self._explicit_proxy_url is not None:
            return self._explicit_proxy_url
        return get_proxy_url(self.settings_path)

    def set_proxy_url(self, url: Optional[str]) -> None:
        cleaned = (url or "").strip().rstrip("/")
        self._explicit_proxy_url = cleaned or None
        set_proxy_url(cleaned, settings_path=self.settings_path)

    def has_token(self) -> bool:
        return bool(self.get_token() or self.get_proxy_url())

    def verify_token(self, token: str, timeout: Optional[float] = None) -> Dict[str, Any]:
        return verify_token(token, timeout=timeout)

    def verify_worker(self, url: str, timeout: Optional[float] = None) -> Dict[str, Any]:
        return verify_worker(url, timeout=timeout)

    # -- endpoints & URLs --
    def search_url(self) -> str:
        proxy = self.get_proxy_url()
        if proxy:
            return f"{proxy}/api/search"
        return f"{API_BASE}/search/person"

    def details_url(self, tmdb_id: int) -> str:
        proxy = self.get_proxy_url()
        if proxy:
            return f"{proxy}/api/person/{int(tmdb_id)}"
        return f"{API_BASE}/person/{int(tmdb_id)}"

    def photo_url(self, profile_path: Optional[str]) -> Optional[str]:
        if not profile_path:
            return None
        proxy = self.get_proxy_url()
        if proxy:
            clean_path = profile_path.lstrip("/")
            return f"{proxy}/image/w185/{clean_path}"
        return f"{IMAGE_BASE}{profile_path}"

    def download_photo(
        self,
        profile_path: Optional[str],
        photo_dir: Optional[str] = None,
        tmdb_id: Optional[int] = None,
        is_thumb: bool = False,
    ) -> Optional[str]:
        target_dir = photo_dir or (os.path.join(self.photo_dir, ".thumbs") if is_thumb else self.photo_dir)
        return download_photo(profile_path, photo_dir=target_dir, tmdb_id=tmdb_id)

    # -- network lookups --
    def search_person(self, query: str, token: Optional[str] = None, page: int = 1) -> List[Dict[str, Any]]:
        tok = token or self.get_token()
        proxy = self.get_proxy_url()
        if not tok and not proxy:
            raise TmdbError("TMDB token or Worker URL not set — add it in Settings → TMDB API Token.")
        data = _request_json(self.search_url(), tok or "",
                             {"query": query, "q": query, "page": page, "include_adult": "false"})
        return data.get("results", []) or []

    def get_person_details(self, tmdb_id: int, token: Optional[str] = None) -> Dict[str, Any]:
        tok = token or self.get_token()
        proxy = self.get_proxy_url()
        if not tok and not proxy:
            raise TmdbError("TMDB token or Worker URL not set — add it in Settings → TMDB API Token.")
        return _request_json(self.details_url(tmdb_id), tok or "", {})

    def search_or_lookup(
        self,
        query: str,
        token: Optional[str] = None,
        female_only: bool = True,
        indian_preference: bool = False,
        existing_heroines: Optional[Dict[str, Dict[str, Any]]] = None,
    ) -> List[Dict[str, Any]]:
        return search_or_lookup_person(
            query=query,
            token=token or self.get_token(),
            female_only=female_only,
            indian_preference=indian_preference,
            existing_heroines=existing_heroines,
        )

    # -- cache proxy methods for direct caller convenience --
    def find_by_id(self, tmdb_id: int) -> Optional[Dict[str, Any]]:
        if self.cache is not None:
            return self.cache.find_by_id(tmdb_id)
        return None

    def find_by_name(self, name: str) -> Optional[Dict[str, Any]]:
        if self.cache is not None:
            return self.cache.find_by_name(name)
        return None

    def search_prefix(self, prefix: str, limit: int = 8) -> List[Dict[str, Any]]:
        if self.cache is not None:
            return self.cache.search_prefix(prefix, limit=limit)
        return []

    def all_records(self) -> List[Dict[str, Any]]:
        if self.cache is not None:
            return self.cache.all_records()
        return []

    # -- deep enrichment logic --
    def enrich_person(
        self,
        tmdb_id: int,
        known_for: Optional[str] = None,
        local_photo: Optional[str] = None,
        force_refresh: bool = False,
        strict: bool = False,
        details: Optional[Dict[str, Any]] = None,
    ) -> Optional[Dict[str, Any]]:
        """Fetch full details and portrait for an actress and commit to SQLite cache.

        Returns the assembled canonical person record dict, or None on failure (when strict=False).
        """
        tid = int(tmdb_id)
        # 1. Consult local cache first unless forced
        if not force_refresh and self.cache is not None:
            try:
                cached = self.cache.find_by_id(tid)
                if cached:
                    return cached
            except Exception as e:
                if strict:
                    raise TmdbError(f"Cache lookup failed for #{tid}: {e}") from e

        # 2. Check credentials / proxy if details not already supplied
        if details is None and not self.has_token():
            if strict:
                raise TmdbError("TMDB token or Worker URL not set — cannot fetch details.")
            return None

        # 3. Retrieve person details if not supplied
        if details is None:
            try:
                details = self.get_person_details(tid)
            except Exception:
                if strict:
                    raise
                return None

        # 4. Download portrait
        photo_path = local_photo
        profile_path = details.get("profile_path")
        if not photo_path and profile_path:
            try:
                photo_path = self.download_photo(profile_path, tmdb_id=tid)
            except Exception:
                photo_path = None

        # 5. Assemble record
        rec = person_from_details(details, known_for=known_for, local_photo=photo_path)

        # 6. Save to cache
        if self.cache is not None:
            try:
                self.cache.save(rec)
            except Exception as e:
                if strict:
                    raise TmdbError(f"Failed to cache record for #{tid}: {e}") from e

        return rec

    def close(self) -> None:
        if self.cache is not None:
            self.cache.close()


_DEFAULT_CLIENT: Optional[TmdbClient] = None


def get_default_client() -> TmdbClient:
    global _DEFAULT_CLIENT
    if _DEFAULT_CLIENT is None:
        _DEFAULT_CLIENT = TmdbClient()
    return _DEFAULT_CLIENT


def enrich_person(
    tmdb_id: int,
    known_for: Optional[str] = None,
    local_photo: Optional[str] = None,
    force_refresh: bool = False,
    strict: bool = False,
    details: Optional[Dict[str, Any]] = None,
    client: Optional[TmdbClient] = None,
) -> Optional[Dict[str, Any]]:
    c = client if client is not None else get_default_client()
    return c.enrich_person(
        tmdb_id=tmdb_id,
        known_for=known_for,
        local_photo=local_photo,
        force_refresh=force_refresh,
        strict=strict,
        details=details,
    )

