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
import logging
import os
import re
import sqlite3
import threading
import time
import unicodedata
from difflib import SequenceMatcher
from typing import Any, Dict, List, Optional, Set, Tuple
from urllib.parse import urlsplit

from actress_resolver import _to_int_or_none
from data_directory import SETTINGS_NAME, get_data_directory
from settings_store import get_settings_store
from version import __version__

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

logger = logging.getLogger(__name__)

API_BASE = "https://api.themoviedb.org/3"
IMAGE_BASE = "https://image.tmdb.org/t/p/w185"

CACHE_DB = "tmdb_cache.db"
PHOTO_DIR = "tmdb_photos"
THUMB_DIRNAME = ".thumbs"

_REQUEST_TIMEOUT = 12


def _with_identity_keys(item: Dict[str, Any]) -> Dict[str, Any]:
    """Ensure a TMDB movie dict carries both ``id`` and ``tmdb_id`` (F-024).

    The TMDB API speaks ``id``; the cache and our vocabulary speak
    ``tmdb_id``. Normalize once at the boundary so consumers can use either
    key. Both keys are kept: ``save_movie`` reads ``id`` and the agent
    vocabulary reads ``tmdb_id``.
    """
    ident = item.get("tmdb_id")
    if ident is None:
        ident = item.get("id")
    if ident is not None:
        item["id"] = item["tmdb_id"] = ident
    return item


# A Worker is allowed a short health probe before the first network call when
# both a Worker URL and a local token are configured (the fallback decision).
_WORKER_HEALTH_TIMEOUT = 5.0
_WORKER_HEALTH_TTL = 60.0

# Person search is typo-tolerant client-side: TMDB has no fuzzy query
# parameter, so a weak literal result triggers a bounded number of correction
# searches.  The composite score blends whole-string similarity with per-token
# similarity, which correctly separates "pooja hedge" -> "Pooja Hegde" from
# unrelated people who merely share a first name.
_PERSON_MATCH_ACCEPT = 0.80
_PERSON_MATCH_FLOOR = 0.65
_PERSON_FUZZY_CUTOFF = 0.75
_MAX_PERSON_FALLBACK_SEARCHES = 2
_MAX_PERSON_RESULTS = 30
# Keep unknown-gender candidates in heroine searches only when there are not
# enough explicit female results to make a useful list.
_UNKNOWN_GENDER_MIN_EXPLICIT_FEMALE = 3
_RETRYABLE_STATUS = frozenset({429, 502, 503, 504})


def default_cache_path() -> str:
    """The TMDB cache inside the Data Directory (never relative to the cwd)."""
    return str(get_data_directory().file(CACHE_DB))


def default_photo_dir() -> str:
    """The photo store inside the Data Directory."""
    return str(get_data_directory().file(PHOTO_DIR))


def thumbnail_dir() -> str:
    """The photo-thumbnail store inside the Data Directory."""
    return os.path.join(default_photo_dir(), THUMB_DIRNAME)


class TmdbError(Exception):
    """Anything that stops a TMDB operation (network, API, keyring)."""


class TmdbAuthError(TmdbError):
    """The token was rejected (HTTP 401) — it needs replacing."""


class TmdbNetworkError(TmdbError):
    """TMDB could not be reached (including a request timeout)."""


class TmdbWorkerConfigError(TmdbError):
    """The Worker is reachable but its TMDB_TOKEN secret is missing."""


# ---------------------------------------------------------------- token ---


def _raw_token_read() -> Optional[str]:
    """The single OS-keyring read behind both token contracts.

    Returns the stored token, or None when the backend is missing or empty.
    Backend exceptions propagate for the wrappers to interpret.
    """

    if keyring is None:
        return None
    return keyring.get_password(SERVICE_NAME, ACCOUNT_NAME) or None


def _read_token_strict() -> Optional[str]:
    """Read the token while preserving keyring failures for callers that save.

    ``get_token`` deliberately remains a best-effort offline read.  Save and
    clear operations, however, need to distinguish an empty keyring from a
    backend that failed, so they use this strict helper instead.
    """
    if keyring is None:
        raise TmdbError("OS keyring is not available on this machine.")
    try:
        return _raw_token_read()
    except Exception:
        # Do not include backend exception text: some keyring implementations
        # can include account or credential material in their messages.
        raise TmdbError("Could not read the TMDB token from the OS keyring.") from None


def _get_token() -> Optional[str]:
    """Read the TMDB Read Access Token from the OS keyring.

    Never raises: no backend / no keyring / any error simply means
    "no token", so the app keeps working offline on the local cache.
    Only ``_set_token`` raises, because a failed *save* must be visible.

    Private: reach it through ``TmdbClient.get_token``.
    """
    try:
        return _raw_token_read()
    except Exception:
        return None


def _set_token(token: str) -> None:
    """Store the TMDB Read Access Token in the OS keyring.

    Private: reach it through ``TmdbClient.set_token``.
    """
    value = (token or "").strip()
    if not value:
        raise TmdbError("TMDB token cannot be empty.")
    if keyring is None:
        raise TmdbError("OS keyring is not available on this machine.")
    try:
        keyring.set_password(SERVICE_NAME, ACCOUNT_NAME, value)
    except Exception:
        raise TmdbError("Could not save the TMDB token to the OS keyring.") from None
    try:
        stored = _read_token_strict()
    except TmdbError:
        raise TmdbError("Token was saved but could not be verified in the OS keyring.") from None
    if stored != value:
        raise TmdbError("Token was saved but could not be verified in the OS keyring.")


def _clear_token() -> None:
    """Remove the token and verify that the keyring no longer returns one.

    Deleting an already-empty keyring is treated as success.  A backend error
    is only ignored when the follow-up read confirms that no token remains.

    Private: reach it through ``TmdbClient.clear_token``.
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


def default_settings_path() -> str:
    """The settings file inside the Data Directory."""
    return str(get_data_directory().file(SETTINGS_NAME))


def _normalize_proxy_url(url: Optional[str]) -> Optional[str]:
    """Normalize a Worker URL to a scheme-qualified, slash-free base URL.

    Users paste ``my-worker.workers.dev`` as often as a full URL.  Verification
    already prepended ``https://``; persisting the raw value used to break every
    later request.  An unparseable or non-http(s) value is treated as "not
    configured" rather than crashing startup.
    """
    cleaned = (url or "").strip().rstrip("/")
    if not cleaned:
        return None
    if "://" not in cleaned:
        cleaned = f"https://{cleaned}"
    parts = urlsplit(cleaned)
    if parts.scheme not in ("http", "https") or not parts.netloc:
        return None
    return cleaned


def _get_proxy_url(settings_path: Optional[str] = None) -> Optional[str]:
    """Read configured Cloudflare Worker gateway URL from a settings file.

    Private: reach it through ``TmdbClient.get_proxy_url``.
    """
    val = get_settings_store(settings_path or default_settings_path()).get("tmdb_proxy_url")
    return _normalize_proxy_url(val)


def _set_proxy_url(url: Optional[str], settings_path: str) -> None:
    """Save Cloudflare Worker gateway URL to the given settings file.

    Private: reach it through ``TmdbClient.set_proxy_url``.
    """
    get_settings_store(settings_path).set("tmdb_proxy_url", _normalize_proxy_url(url))


def _verify_worker(url: str, timeout: Optional[float] = None) -> Dict[str, Any]:
    """Check health and connectivity of a Cloudflare Worker gateway endpoint.

    Private: reach it through ``TmdbClient.verify_worker``.
    """
    cleaned = _normalize_proxy_url(url)
    if not cleaned:
        raise TmdbError("Worker URL must be a valid http(s) URL.")
    target = f"{cleaned}/health"
    try:
        resp = _http_get(target, timeout=timeout or _REQUEST_TIMEOUT)
        if resp.status_code != 200:
            raise TmdbError(f"Worker returned status {resp.status_code}")
        data = resp.json()
        if not isinstance(data, dict):
            raise TmdbError("Invalid response from Worker: expected a JSON object.")
        return data
    except requests.RequestException:
        raise TmdbNetworkError("Could not reach Cloudflare Worker.") from None
    except Exception as exc:
        raise TmdbError(f"Invalid response from Worker: {exc}") from None


# ------------------------------------------------------------- API urls ---


def _search_url(proxy_url: Optional[str] = None) -> str:
    """Person-search endpoint. Private: reach it through ``TmdbClient.search_url``."""
    if proxy_url:
        return f"{proxy_url}/proxy/search/person"
    return f"{API_BASE}/search/person"


def _authentication_url() -> str:
    """TMDB endpoint used to validate a v4 Read Access Token."""
    return f"{API_BASE}/authentication"


def _details_url(tmdb_id: int, proxy_url: Optional[str] = None) -> str:
    """Person-details endpoint. Private: reach it through ``TmdbClient.details_url``."""
    if proxy_url:
        return f"{proxy_url}/proxy/person/{int(tmdb_id)}"
    return f"{API_BASE}/person/{int(tmdb_id)}"


def _photo_url(profile_path: Optional[str], proxy_url: Optional[str] = None) -> Optional[str]:
    """Profile-photo URL. Private: reach it through ``TmdbClient.photo_url``."""
    if not profile_path:
        return None
    if proxy_url:
        clean_path = profile_path.lstrip("/")
        return f"{proxy_url}/image/w185/{clean_path}"
    return f"{IMAGE_BASE}{profile_path}"


_SESSION: Optional[Any] = None
_ORIGINAL_REQUESTS_GET = getattr(requests, "get", None) if requests else None


def _get_session() -> Any:
    global _SESSION
    if _SESSION is None and requests is not None:
        _SESSION = requests.Session()
        if HTTPAdapter is not None and Retry is not None:
            # Transport-level retries are deliberately disabled: _request_json
            # owns the single bounded retry so the retry policy is explicit,
            # testable, and shared by direct TMDB and Worker calls.
            retries = Retry(total=0, raise_on_status=False)
            adapter = HTTPAdapter(max_retries=retries)
            _SESSION.mount("https://", adapter)
            _SESSION.mount("http://", adapter)
        _SESSION.headers.update(
            {
                # Honest UA (F-048): TMDB's Bearer-token API needs no browser
                # masquerade, and no bot-blocking is documented.
                "User-Agent": f"ClipRenamer/{__version__}",
            }
        )
    return _SESSION


def _http_get(url: str, **kwargs) -> Any:
    if requests is None:
        raise TmdbError("The 'requests' package is not installed (uv sync (or: pip install requests)).")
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


def _auth_token(token: Optional[str], proxy_url: Optional[str]) -> str:
    """A configured Worker owns credentials; never forward the local token."""
    if proxy_url:
        return ""
    return (token or "").strip()


def _response_error_detail(resp: Any) -> str:
    """Best-effort extraction of a short error string from a non-200 body."""
    try:
        payload = resp.json()
    except Exception:
        return ""
    if isinstance(payload, dict):
        return str(payload.get("error") or payload.get("status_message") or "").strip()
    return ""


def _retry_delay_seconds(resp: Any) -> float:
    """A short, capped wait for a transient TMDB/Worker response."""
    headers = getattr(resp, "headers", None)
    retry_after = headers.get("Retry-After") if hasattr(headers, "get") else None
    try:
        delay = float(retry_after)
    except (TypeError, ValueError):
        delay = 0.5
    return max(0.1, min(delay, 2.0))


def _request_json(
    url: str,
    token: str,
    params: Dict[str, Any],
    timeout: Optional[float] = None,
    via_proxy: bool = False,
) -> Dict[str, Any]:
    if requests is None:
        raise TmdbError("The 'requests' package is not installed (uv sync (or: pip install requests)).")

    resp = None
    for attempt in range(2):
        try:
            resp = _http_get(url, headers=_headers(token), params=params, timeout=timeout or _REQUEST_TIMEOUT)
        except requests.RequestException:
            raise TmdbNetworkError("Network error talking to TMDB.") from None
        if resp.status_code not in _RETRYABLE_STATUS or attempt == 1:
            break
        # A Worker missing its secret is a permanent configuration error, not
        # a transient edge failure; retrying only delays the actionable error.
        detail = _response_error_detail(resp)
        if via_proxy and resp.status_code >= 500 and "TMDB_TOKEN" in detail:
            break
        # TMDB/Cloudflare occasionally returns a transient 429/5xx.  One
        # bounded retry recovers without stalling the live typeahead.
        time.sleep(_retry_delay_seconds(resp))

    if resp.status_code == 401:
        if via_proxy:
            raise TmdbAuthError("The Worker's TMDB_TOKEN was rejected (401). Update the secret in Cloudflare.")
        raise TmdbAuthError(
            "TMDB rejected the token (401). Paste a fresh Read Access Token in Settings → TMDB API Token."
        )
    if resp.status_code != 200:
        detail = _response_error_detail(resp)
        if via_proxy and resp.status_code >= 500 and "TMDB_TOKEN" in detail:
            raise TmdbWorkerConfigError(
                "The Worker has no TMDB_TOKEN configured. Set the secret in Cloudflare, "
                "or configure a local token so the app can use TMDB directly."
            )
        suffix = f": {detail}" if detail else "."
        raise TmdbError(f"TMDB API error ({resp.status_code}){suffix}")
    try:
        return resp.json()
    except ValueError:
        raise TmdbError("TMDB returned an invalid response.") from None


def _verify_token(token: str, timeout: Optional[float] = None) -> Dict[str, Any]:
    """Validate a TMDB v4 Read Access Token without storing it.

    TMDB's authenticated ``/3/authentication`` endpoint accepts the token in
    the Bearer header.  The returned payload is intentionally passed through
    for callers that need it, but the token itself is never logged or echoed.

    Private: reach it through ``TmdbClient.verify_token``.
    """
    value = (token or "").strip()
    if not value:
        raise TmdbError("TMDB token cannot be empty.")
    bounded_timeout = _REQUEST_TIMEOUT if timeout is None else max(0.1, min(float(timeout), float(_REQUEST_TIMEOUT)))
    return _request_json(_authentication_url(), value, {}, bounded_timeout)


def _search_person(
    query: str,
    token: Optional[str] = None,
    page: int = 1,
    proxy_url: Optional[str] = None,
    timeout: Optional[float] = None,
) -> List[Dict[str, Any]]:
    """Search TMDB people. Returns the raw ``results`` list (may be empty).

    Private: credentials and proxy are resolved once by ``TmdbClient`` —
    reach it through ``TmdbClient.search_person``.
    """
    if not token and not proxy_url:
        raise TmdbError("TMDB token or Worker URL not set — add it in Settings → TMDB API Token.")
    data = _request_json(
        _search_url(proxy_url),
        _auth_token(token, proxy_url),
        {"query": query, "page": page, "include_adult": "false"},
        timeout=timeout,
        via_proxy=bool(proxy_url),
    )
    return data.get("results", []) or []


def _get_person_details(tmdb_id: int, token: Optional[str] = None, proxy_url: Optional[str] = None) -> Dict[str, Any]:
    """Full person record from TMDB (biography, aliases, birthday, …).

    Private: reach it through ``TmdbClient.get_person_details``.
    """
    if not token and not proxy_url:
        raise TmdbError("TMDB token or Worker URL not set — add it in Settings → TMDB API Token.")
    return _request_json(
        _details_url(tmdb_id, proxy_url),
        _auth_token(token, proxy_url),
        {},
        via_proxy=bool(proxy_url),
    )


def _search_media(
    query: str,
    token: Optional[str] = None,
    media_type: str = "all",  # "all", "movie", "tv"
    page: int = 1,
    proxy_url: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """Search TMDB movies and/or TV series. Returns normalized list of candidate media dicts.

    Private: reach it through ``TmdbClient.search_media``.
    """
    if not token and not proxy_url:
        raise TmdbError("TMDB token or Worker URL not set — add it in Settings → TMDB API Token.")

    # Determine endpoint
    if proxy_url:
        url = f"{proxy_url}/proxy/search/{media_type if media_type in ('movie', 'tv') else 'multi'}"
    elif media_type == "movie":
        url = f"{API_BASE}/search/movie"
    elif media_type == "tv":
        url = f"{API_BASE}/search/tv"
    else:
        url = f"{API_BASE}/search/multi"

    data = _request_json(
        url,
        _auth_token(token, proxy_url),
        {"query": query, "page": page, "include_adult": "false"},
        via_proxy=bool(proxy_url),
    )
    raw_results = data.get("results", []) or []
    results: List[Dict[str, Any]] = []

    for item in raw_results:
        m_type = item.get("media_type") or ("tv" if "first_air_date" in item else "movie")
        if m_type not in ("movie", "tv"):
            continue
        title = item.get("title") or item.get("name") or ""
        date_str = item.get("release_date") or item.get("first_air_date") or ""
        year = str(date_str)[:4] if len(str(date_str)) >= 4 else ""
        tmdb_id = item.get("id")
        web_url = f"https://www.themoviedb.org/{m_type}/{tmdb_id}" if tmdb_id else ""
        results.append(
            _with_identity_keys(
                {
                    "id": tmdb_id,
                    "title": title,
                    "year": year,
                    "media_type": m_type,
                    "poster_path": item.get("poster_path"),
                    "overview": item.get("overview", "") or "",
                    "popularity": float(item.get("popularity") or 0.0),
                    "url": web_url,
                }
            )
        )
    return results


def _get_media_credits(
    tmdb_id: int,
    media_type: str = "movie",
    token: Optional[str] = None,
    female_only: bool = True,
    limit: int = 8,
    proxy_url: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """Fetches cast members for a movie or TV show.
    Returns female performers ordered by billing order, with fallback to all cast if no gender tagged.

    Private: reach it through ``TmdbClient.get_media_credits``.
    """
    if not token and not proxy_url:
        raise TmdbError("TMDB token or Worker URL not set — add it in Settings → TMDB API Token.")

    endpoint = "tv" if media_type == "tv" else "movie"
    url = (
        f"{proxy_url}/proxy/{endpoint}/{int(tmdb_id)}/credits"
        if proxy_url
        else f"{API_BASE}/{endpoint}/{int(tmdb_id)}/credits"
    )
    data = _request_json(
        url,
        _auth_token(token, proxy_url),
        {},
        via_proxy=bool(proxy_url),
    )
    cast = data.get("cast", []) or []

    # Sort by billing order
    cast.sort(key=lambda c: c.get("order", 999))

    results: List[Dict[str, Any]] = []
    # Primary pass: female performers (gender == 1)
    for person in cast:
        if person.get("gender") == 1:
            results.append(
                {
                    "id": person.get("id"),
                    "name": person.get("name", ""),
                    "character": person.get("character", ""),
                    "profile_path": person.get("profile_path"),
                    "order": person.get("order", 999),
                }
            )
            if len(results) >= limit:
                break

    # Defensive fallback: if no female performers were tagged with gender==1, take top billed cast
    if not results and not female_only:
        for person in cast[:limit]:
            results.append(
                {
                    "id": person.get("id"),
                    "name": person.get("name", ""),
                    "character": person.get("character", ""),
                    "profile_path": person.get("profile_path"),
                    "order": person.get("order", 999),
                }
            )

    return results


# ----------------------------------------------------------- query helpers ---

RE_TMDB_PERSON_URL = re.compile(r"(?:https?://)?(?:www\.)?themoviedb\.org/person/(\d+)(?:-[^/\s?]*)?", re.IGNORECASE)
RE_TMDB_ID_CODE = re.compile(r"^(?:TMDB[:\s-]*)?(\d+)$", re.IGNORECASE)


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


def _normalize_person_name(value: Any) -> str:
    """Case/accent/punctuation-insensitive form used for typo scoring."""
    text = unicodedata.normalize("NFKD", str(value or ""))
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    text = text.casefold()
    text = re.sub(r"[^\w\s]", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def person_match_score(query: str, candidate: str) -> float:
    """Composite 0..1 similarity between a search query and a person name.

    Whole-string similarity alone under-scores swapped or mildly misspelled
    tokens ("pooja hedge" vs "Pooja Hegde"), while per-token similarity alone
    over-scores unrelated people who share a common first name.  Blending the
    two handles both cases:
      "pooja hedge" -> "Pooja Hegde"  ≈ 0.90
      "pooja hedge" -> "Pooja Bhatt"  ≈ 0.62
    """
    q_norm = _normalize_person_name(query)
    c_norm = _normalize_person_name(candidate)
    if not q_norm or not c_norm:
        return 0.0
    if q_norm == c_norm:
        return 1.0

    full = SequenceMatcher(None, q_norm, c_norm).ratio()
    q_tokens = q_norm.split()
    c_tokens = c_norm.split()
    token_scores = []
    for q_token in q_tokens:
        best = max((SequenceMatcher(None, q_token, c_token).ratio() for c_token in c_tokens), default=0.0)
        token_scores.append(best)
    token_quality = sum(token_scores) / len(token_scores)
    # A single-token query is a normal prefix/partial search ("pooja"), not a
    # typo; its best per-token match is the right signal.
    if len(q_tokens) == 1:
        return max(full, token_quality)
    return 0.5 * full + 0.5 * token_quality


def _person_match_kind(query: str, candidate: str, score: float) -> str:
    """Classify a match for UI badges and for deciding if fallback is needed."""
    q_norm = _normalize_person_name(query)
    c_norm = _normalize_person_name(candidate)
    if not q_norm or not c_norm:
        return "weak"
    if q_norm == c_norm:
        return "exact"
    if c_norm.startswith(f"{q_norm} ") or q_norm in c_norm.split():
        return "prefix"
    if score >= _PERSON_MATCH_ACCEPT:
        return "close"
    return "weak"


def _annotate_person(person: Dict[str, Any], query: str) -> Dict[str, Any]:
    """Copy a raw TMDB person result and attach match metadata."""
    item = dict(person)
    name = str(item.get("name") or "")
    score = person_match_score(query, name)
    item["_match_score"] = round(score, 6)
    item["_match_kind"] = _person_match_kind(query, name, score)
    return item


def _has_strong_person_match(items: List[Dict[str, Any]]) -> bool:
    return any(item.get("_match_kind") in ("exact", "prefix", "close") for item in items)


def _sort_person_results(items: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    return sorted(
        items,
        key=lambda item: (
            -float(item.get("_match_score") or 0.0),
            -float(item.get("popularity") or 0.0),
            str(item.get("name") or "").casefold(),
        ),
    )


def _fallback_person_queries(query: str) -> List[str]:
    """Bounded token fallbacks for a typo'd multi-token name.

    The surname token is tried first because it is usually more distinctive
    for actress searches; the first token is the safe second probe.
    """
    tokens = [tok for tok in _normalize_person_name(query).split() if len(tok) >= 3]
    if len(tokens) < 2:
        return []
    ordered = [tokens[-1], tokens[0]]
    for token in sorted(tokens, key=len, reverse=True):
        if len(token) >= 4 and token not in ordered:
            ordered.append(token)
    return ordered[:2]


def find_fuzzy_person_names(
    query: str,
    existing_heroines: Optional[Dict[str, Dict[str, Any]]] = None,
    cache: Any = None,
    limit: int = 2,
) -> List[str]:
    """Canonical local names that look like a typo'd query.

    Uses the same composite score as live ranking so "pooja hedge" finds a
    cached/codebook "Pooja Hegde" and queries that canonical name directly.
    """
    q_norm = _normalize_person_name(query)
    if not q_norm:
        return []

    candidates: Dict[str, str] = {}

    def _add(text: Any, canonical: str) -> None:
        norm = _normalize_person_name(text)
        if norm and norm not in candidates:
            candidates[norm] = canonical

    for name, data in (existing_heroines or {}).items():
        if not isinstance(data, dict):
            continue
        _add(name, str(name))
        for alias in data.get("aliases") or []:
            _add(alias, str(name))

    if cache is not None:
        try:
            records = cache.all_records()
        except Exception:
            records = []
        for rec in records:
            if not isinstance(rec, dict):
                continue
            canonical = str(rec.get("name") or "")
            if not canonical:
                continue
            _add(canonical, canonical)
            for alias in rec.get("aliases") or []:
                _add(alias, canonical)

    scored = []
    for norm, canonical in candidates.items():
        score = person_match_score(q_norm, norm)
        if score >= _PERSON_FUZZY_CUTOFF:
            scored.append((score, canonical))
    scored.sort(key=lambda pair: (-pair[0], pair[1].casefold()))

    result: List[str] = []
    seen = set()
    for _, canonical in scored:
        key = canonical.casefold()
        if key in seen:
            continue
        seen.add(key)
        result.append(canonical)
        if len(result) >= limit:
            break
    return result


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

    # No flat-file fallback: callers pass the in-memory actress data.
    db = existing_heroines or {}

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


def _search_person_with_fallback(
    query: str,
    token: Optional[str] = None,
    page: int = 1,
    proxy_url: Optional[str] = None,
    *,
    cache: Any = None,
    existing_heroines: Optional[Dict[str, Dict[str, Any]]] = None,
    timeout: Optional[float] = None,
) -> List[Dict[str, Any]]:
    """TMDB person search with bounded typo correction.

    The literal query is always attempted first.  Only when it has no credible
    match do we spend up to ``_MAX_PERSON_FALLBACK_SEARCHES`` extra requests:
    local cache/codebook names first, then distinctive query tokens.  No result
    is ever auto-selected — corrected candidates are ranked first and flagged
    so the UI can label them as close matches.
    """
    primary = (
        _search_person(query, token, page, proxy_url)
        if timeout is None
        else _search_person(query, token, page, proxy_url, timeout=timeout)
    )
    annotated = [_annotate_person(person, query) for person in primary if isinstance(person, dict)]
    if page != 1 or _has_strong_person_match(annotated):
        return _sort_person_results(annotated)

    merged: Dict[int, Dict[str, Any]] = {}
    for item in annotated:
        tid = _to_int_or_none(item.get("id"))
        if tid is not None:
            merged[tid] = item

    fallback_queries: List[str] = []
    query_norm = _normalize_person_name(query)
    fallback_norms = {query_norm}

    def _add_fallback(value: Any) -> None:
        candidate = str(value or "").strip()
        norm = _normalize_person_name(candidate)
        if not norm or norm in fallback_norms:
            return
        fallback_norms.add(norm)
        fallback_queries.append(candidate)

    for name in find_fuzzy_person_names(query, existing_heroines, cache, limit=2):
        _add_fallback(name)
    for token_text in _fallback_person_queries(query):
        _add_fallback(token_text)

    budget = _MAX_PERSON_FALLBACK_SEARCHES
    for fallback_query in fallback_queries:
        if budget <= 0:
            break
        budget -= 1
        try:
            extra = (
                _search_person(fallback_query, token, 1, proxy_url)
                if timeout is None
                else _search_person(fallback_query, token, 1, proxy_url, timeout=timeout)
            )
        except (TmdbAuthError, TmdbWorkerConfigError):
            # Credential/configuration failures must reach the UI; a fallback
            # probe is not allowed to hide them.
            raise
        except TmdbError as exc:
            logger.info("TMDB typo fallback %r failed: %s", fallback_query, exc)
            continue
        except Exception:
            logger.exception("Unexpected TMDB typo fallback failure for %r", fallback_query)
            continue

        extra_annotated = [_annotate_person(person, query) for person in extra if isinstance(person, dict)]
        for item in extra_annotated:
            tid = _to_int_or_none(item.get("id"))
            if tid is None:
                continue
            existing = merged.get(tid)
            if existing is None or float(item.get("_match_score") or 0.0) > float(existing.get("_match_score") or 0.0):
                merged[tid] = item
        if _has_strong_person_match(extra_annotated):
            break

    results = list(merged.values())
    if any(_has_strong_person_match([item]) for item in results):
        results = [
            item
            for item in results
            if float(item.get("_match_score") or 0.0) >= _PERSON_MATCH_FLOOR
            or item.get("_match_kind") in ("exact", "prefix", "close")
        ]
    else:
        results = [item for item in results if float(item.get("_match_score") or 0.0) >= _PERSON_MATCH_FLOOR]
        if not results:
            results = annotated
    return _sort_person_results(results)[:_MAX_PERSON_RESULTS]


def _search_or_lookup_person(
    query: str,
    token: Optional[str] = None,
    proxy_url: Optional[str] = None,
    female_only: bool = True,
    indian_preference: bool = False,
    existing_heroines: Optional[Dict[str, Dict[str, Any]]] = None,
    cache: Any = None,
) -> List[Dict[str, Any]]:
    """Resolve a single query (URL, ID, or name) into standardized result dicts.

    When ``indian_preference`` is True, resolves single-name mononyms against local
    heroine aliases (e.g. 'samantha' -> 'Samantha Ruth Prabhu'), queries TMDB across
    multiple pages, and boosts Indian cinema candidates to the top.  Name searches
    also apply the bounded typo correction from ``_search_person_with_fallback``.

    Private: credentials and proxy are resolved once by ``TmdbClient`` —
    reach it through ``TmdbClient.search_or_lookup``.
    """
    parsed = parse_search_query(query)
    if parsed["type"] == "empty":
        return []

    if not token and not proxy_url:
        raise TmdbError("TMDB token or Worker URL not set — add it in Settings → TMDB API Token.")

    if parsed["type"] == "id":
        tid = parsed["value"]
        try:
            details = _get_person_details(tid, token, proxy_url)
        except TmdbError:
            raise
        except Exception:
            return []
        gender = details.get("gender", 0)
        if female_only and gender not in (1, 0, None):
            return []
        is_ind = is_indian_person(details)
        return [
            {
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
                "match_score": 1.0,
                "match_kind": "exact",
            }
        ]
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
        last_error: Optional[TmdbError] = None

        for q_text in queries_to_run:
            pages = [1, 2] if (indian_preference and q_text == name_query) else [1]
            for pg in pages:
                try:
                    if q_text == name_query and pg == 1:
                        # Only the literal first page gets typo correction;
                        # alias expansions and page 2 are already deliberate
                        # probes and must not multiply network calls.
                        page_results = _search_person_with_fallback(
                            q_text,
                            token,
                            page=pg,
                            proxy_url=proxy_url,
                            cache=cache,
                            existing_heroines=existing_heroines,
                        )
                    else:
                        page_results = _search_person(q_text, token, pg, proxy_url)
                except (TmdbAuthError, TmdbWorkerConfigError):
                    raise
                except TmdbError as exc:
                    last_error = exc
                    page_results = []
                except Exception:
                    page_results = []
                if not page_results:
                    break
                for person in page_results:
                    tid = _to_int_or_none(person.get("id"))
                    if tid is None or tid in seen_ids:
                        continue
                    seen_ids.add(tid)
                    raw_candidates.append(person)
                if len(page_results) < 20:
                    break

        if not raw_candidates and last_error is not None:
            # A failed first search must surface as an error, not as a silent
            # "no results" — otherwise auth/config problems look like a typo.
            raise last_error

        explicit_female_count = sum(1 for person in raw_candidates if person.get("gender") == 1)

        results = []
        for person in raw_candidates:
            gender = person.get("gender", 0)
            if female_only:
                if gender not in (1, 0, None):
                    continue
                if gender in (0, None) and explicit_female_count >= _UNKNOWN_GENDER_MIN_EXPLICIT_FEMALE:
                    # Unknown-gender entries are only a useful fallback when
                    # explicit female results are scarce.
                    continue
            tid = _to_int_or_none(person.get("id"))
            if tid is None:
                continue

            p_name = person.get("name") or ""
            is_ind = is_indian_person(person)
            is_alias_match = p_name.casefold() in alias_matches

            if is_alias_match:
                is_ind = True

            match_score = person.get("_match_score")
            if match_score is None:
                match_score = person_match_score(name_query, p_name)
            match_kind = person.get("_match_kind") or _person_match_kind(name_query, p_name, float(match_score))

            results.append(
                {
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
                    "match_score": float(match_score or 0.0),
                    "match_kind": match_kind,
                }
            )

        if indian_preference:

            def _rank_key(item: Dict[str, Any]):
                kind = item.get("match_kind")
                match_tier = 2 if kind in ("exact", "prefix") else 1 if kind == "close" else 0
                alias_tier = 1 if item.get("is_alias_match") else 0
                indian_tier = 1 if item.get("is_indian") else 0
                return (
                    -match_tier,
                    -alias_tier,
                    -indian_tier,
                    -float(item.get("match_score") or 0.0),
                    -float(item.get("popularity") or 0.0),
                )

            results.sort(key=_rank_key)
        else:
            results.sort(
                key=lambda item: (
                    -float(item.get("match_score") or 0.0),
                    -float(item.get("popularity") or 0.0),
                )
            )

        return results


# ---------------------------------------------------------------- photo ---


def _download_photo(
    profile_path: Optional[str],
    photo_dir: Optional[str] = None,
    tmdb_id: Optional[int] = None,
    proxy_url: Optional[str] = None,
) -> Optional[str]:
    """Download a profile photo; returns the local path, or None on failure.

    Never raises — a missing photo must not break identification.

    Private: reach it through ``TmdbClient.download_photo``.
    """
    photo_dir = photo_dir or default_photo_dir()
    url = _photo_url(profile_path, proxy_url)
    if not url or requests is None:
        return None
    try:
        os.makedirs(photo_dir, exist_ok=True)
    except OSError:
        return None
    fname = f"tmdb_{tmdb_id}.jpg" if tmdb_id else f"tmdb_{abs(hash(profile_path)) % 10**8}.jpg"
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

CREATE TABLE IF NOT EXISTS tmdb_movie (
    tmdb_id        INTEGER PRIMARY KEY,
    media_type     TEXT NOT NULL DEFAULT 'movie',
    title          TEXT NOT NULL,
    year           TEXT NOT NULL DEFAULT '',
    poster_path    TEXT,
    overview       TEXT,
    cast_json      TEXT NOT NULL DEFAULT '[]',
    fetched_at     TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_tmdb_movie_title ON tmdb_movie(title);
"""


def person_record(
    tmdb_id: int,
    name: str,
    aliases: Optional[List[str]] = None,
    profile_path: Optional[str] = None,
    local_photo: Optional[str] = None,
    known_for: Optional[str] = None,
    biography: Optional[str] = None,
    birthday: Optional[str] = None,
    place_of_birth: Optional[str] = None,
    popularity: Optional[float] = None,
) -> Dict[str, Any]:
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


def person_from_details(
    details: Dict[str, Any], known_for: Optional[str] = None, local_photo: Optional[str] = None
) -> Dict[str, Any]:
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
    for item in result.get("known_for") or []:
        title = item.get("title") or item.get("name")
        if title and title not in titles:
            titles.append(title)
    return ", ".join(titles[:3])


class TmdbCache:
    """SQLite cache of TMDB person records. Name/alias lookup is
    case-insensitive so the filename resolver finds cached actresses
    without touching the network."""

    def __init__(self, db_path: Optional[str] = None):
        self.db_path = db_path or default_cache_path()
        self._lock = threading.RLock()
        self._name_index: Optional[Dict[str, Dict[str, Any]]] = None
        self._conn = sqlite3.connect(self.db_path, check_same_thread=False, timeout=30.0)
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            try:
                self._conn.execute("PRAGMA journal_mode=WAL;")
            except Exception:
                pass
            # Explicit per-connection busy_timeout, matching AppDatabase
            # (database/connection.py): the GUI's TMDB cache reads/writes run
            # on the UI thread while CLI/MCP enrich_movie writes can land at
            # the same time — both must wait on locks, never fail fast.
            self._conn.execute("PRAGMA busy_timeout = 30000;")
            self._conn.executescript(_SCHEMA)
            self._conn.commit()

    # -- reads ------------------------------------------------------
    def _row_to_record(self, row: sqlite3.Row) -> Dict[str, Any]:
        rec = dict(row)
        try:
            parsed_aliases = json.loads(rec.get("aliases") or "[]")
            rec["aliases"] = parsed_aliases if isinstance(parsed_aliases, list) else []
        except (TypeError, ValueError):
            rec["aliases"] = []
        return rec

    def find_by_id(self, tmdb_id: int) -> Optional[Dict[str, Any]]:
        with self._lock:
            cur = self._conn.execute("SELECT * FROM tmdb_person WHERE tmdb_id = ?", (int(tmdb_id),))
            row = cur.fetchone()
            return self._row_to_record(row) if row else None

    def get_by_name(self, name: str) -> Optional[Dict[str, Any]]:
        """Exact name-or-alias match (case-insensitive). Used by the
        filename resolver: cache hit → ``TMDB<id>``."""
        want = (name or "").strip().lower()
        if not want:
            return None
        with self._lock:
            if self._name_index is None:
                self._name_index = {}
                for rec in self.all_records():
                    self._name_index.setdefault(rec["name"].lower(), rec)
                    for alias in rec["aliases"]:
                        self._name_index.setdefault(alias.lower(), rec)
            return self._name_index.get(want)

    def search_prefix(self, prefix: str, limit: int = 8) -> List[Dict[str, Any]]:
        """Prefix matches for the as-you-type dropdown (name or alias)."""
        p = (prefix or "").strip().lower()
        if len(p) < 2:
            return []
        hits: List[Dict[str, Any]] = []
        for rec in self.all_records():
            if rec["name"].lower().startswith(p) or any(a.lower().startswith(p) for a in rec["aliases"]):
                hits.append(rec)
                if len(hits) >= limit:
                    break
        return hits

    def all_records(self) -> List[Dict[str, Any]]:
        with self._lock:
            cur = self._conn.execute("SELECT * FROM tmdb_person ORDER BY name COLLATE NOCASE")
            return [self._row_to_record(r) for r in cur.fetchall()]

    def all_movies(self) -> List[Dict[str, Any]]:
        """Every cached movie/tv record, by title. Read side of ``tmdb.cache``."""
        with self._lock:
            cur = self._conn.execute("SELECT * FROM tmdb_movie ORDER BY title COLLATE NOCASE")
            return [self._row_to_movie_record(r) for r in cur.fetchall()]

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
                (
                    int(person["tmdb_id"]),
                    person.get("name") or "",
                    json.dumps(person.get("aliases") or []),
                    person.get("profile_path"),
                    person.get("local_photo"),
                    person.get("known_for"),
                    person.get("biography"),
                    person.get("birthday"),
                    person.get("place_of_birth"),
                    person.get("popularity"),
                    person.get("fetched_at") or time.strftime("%Y-%m-%dT%H:%M:%S"),
                ),
            )
            self._conn.commit()
            if self._name_index is not None:
                rec = self._row_to_record(
                    self._conn.execute(
                        "SELECT * FROM tmdb_person WHERE tmdb_id = ?", (int(person["tmdb_id"]),)
                    ).fetchone()
                )
                for key, indexed in list(self._name_index.items()):
                    if indexed["tmdb_id"] == rec["tmdb_id"]:
                        del self._name_index[key]
                self._name_index.setdefault(rec["name"].lower(), rec)
                for alias in rec["aliases"]:
                    self._name_index.setdefault(alias.lower(), rec)

    def close(self) -> None:
        with self._lock:
            try:
                self._conn.close()
            except Exception:
                pass

    # -- movie writes & reads ----------------------------------------

    @staticmethod
    def _row_to_movie_record(row: sqlite3.Row) -> Dict[str, Any]:
        rec = dict(row)
        _with_identity_keys(rec)
        try:
            parsed_cast = json.loads(rec.get("cast_json") or "[]")
            rec["cast"] = parsed_cast if isinstance(parsed_cast, list) else []
        except (TypeError, ValueError):
            rec["cast"] = []
        return rec

    def save_movie(self, movie: Dict[str, Any]) -> None:
        """Insert or replace a movie/tv record and its cast list."""
        with self._lock:
            self._conn.execute(
                """INSERT INTO tmdb_movie
                   (tmdb_id, media_type, title, year, poster_path, overview, cast_json, fetched_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(tmdb_id) DO UPDATE SET
                     media_type=excluded.media_type, title=excluded.title,
                     year=excluded.year, poster_path=excluded.poster_path,
                     overview=excluded.overview, cast_json=excluded.cast_json,
                     fetched_at=excluded.fetched_at""",
                (
                    int(movie["id"]),
                    movie.get("media_type", "movie"),
                    movie.get("title", ""),
                    str(movie.get("year", "")),
                    movie.get("poster_path"),
                    movie.get("overview", ""),
                    json.dumps(movie.get("cast") if isinstance(movie.get("cast"), list) else []),
                    movie.get("fetched_at") or time.strftime("%Y-%m-%dT%H:%M:%S"),
                ),
            )
            self._conn.commit()

    def find_movie_by_id(self, tmdb_id: int) -> Optional[Dict[str, Any]]:
        with self._lock:
            cur = self._conn.execute("SELECT * FROM tmdb_movie WHERE tmdb_id = ?", (int(tmdb_id),))
            row = cur.fetchone()
            if not row:
                return None
            return self._row_to_movie_record(row)

    def find_movie_by_title(self, title: str, year: Optional[str] = None) -> Optional[Dict[str, Any]]:
        want = (title or "").strip().lower()
        if not want:
            return None
        with self._lock:
            if year:
                cur = self._conn.execute(
                    "SELECT * FROM tmdb_movie WHERE LOWER(title) = ? AND year = ?",
                    (want, str(year)),
                )
            else:
                cur = self._conn.execute(
                    "SELECT * FROM tmdb_movie WHERE LOWER(title) = ? ORDER BY year DESC",
                    (want,),
                )
            row = cur.fetchone()
            if not row:
                return None
            return self._row_to_movie_record(row)

    def search_cached_movies(self, prefix: str, limit: int = 8) -> List[Dict[str, Any]]:
        p = (prefix or "").strip().lower()
        if not p:
            return []
        with self._lock:
            cur = self._conn.execute(
                "SELECT * FROM tmdb_movie WHERE LOWER(title) LIKE ? ORDER BY year DESC LIMIT ?",
                (f"%{p}%", limit),
            )
            results = []
            for row in cur.fetchall():
                results.append(self._row_to_movie_record(row))
            return results


# ------------------------------------------------------------- deep client ---


class TmdbClient:
    """Cohesive facade encapsulating TMDB credentials, Cloudflare Worker gateway,
    SQLite cache, photo storage, network querying, and one-call actress enrichment.
    """

    def __init__(
        self,
        db_path: Optional[str] = None,
        photo_dir: Optional[str] = None,
        settings_path: Optional[str] = None,
        proxy_url: Optional[str] = None,
        cache: Optional[TmdbCache] = None,
    ):
        self.db_path = db_path or default_cache_path()
        self.photo_dir = photo_dir or default_photo_dir()
        self.settings_path = settings_path or default_settings_path()
        # None means "read the settings file"; "" is an explicit override that
        # disables a proxy stored in settings.
        self._explicit_proxy_url = proxy_url if proxy_url in (None, "") else (_normalize_proxy_url(proxy_url) or "")
        self._worker_health: Optional[Dict[str, Any]] = None
        self._worker_health_at = 0.0
        if cache is not None:
            self.cache: Optional[TmdbCache] = cache
        else:
            try:
                self.cache = TmdbCache(self.db_path)
            except Exception as exc:
                # Losing the cache degrades to "always ask the network"; say so loudly
                # rather than silently disabling it.
                logger.warning("TMDB cache unavailable at %s: %s", self.db_path, exc)
                self.cache = None

    # -- credentials & proxy --
    def get_token(self) -> Optional[str]:
        """Best-effort keyring read used by lookups; never raises (F-051)."""
        return _get_token()

    def set_token(self, token: str) -> None:
        _set_token(token)

    def clear_token(self) -> None:
        _clear_token()

    def get_proxy_url(self) -> Optional[str]:
        if self._explicit_proxy_url is not None:
            return self._explicit_proxy_url or None
        return _get_proxy_url(self.settings_path)

    def set_proxy_url(self, url: Optional[str]) -> None:
        cleaned = _normalize_proxy_url(url)
        if (url or "").strip() and cleaned is None:
            # Do not clear a previously saved Worker URL because of a typo.
            raise TmdbError("Worker URL must be a valid http(s) URL.")
        self._explicit_proxy_url = cleaned
        self._worker_health = None
        self._worker_health_at = 0.0
        _set_proxy_url(cleaned, settings_path=self.settings_path)

    def _network_target(self, token: Optional[str] = None) -> Tuple[Optional[str], Optional[str]]:
        """Resolve (proxy_url, token) for a network call.

        A configured Worker owns credentials: the local token is never sent
        through it.  If the Worker reports no ``TMDB_TOKEN`` secret and a local
        token exists, fall back to direct TMDB so the app keeps working.
        """
        proxy = self.get_proxy_url()
        local_token = token or self.get_token()
        if not proxy:
            return None, local_token
        if local_token and (self._worker_health is None or time.time() - self._worker_health_at > _WORKER_HEALTH_TTL):
            try:
                health = _verify_worker(proxy, timeout=_WORKER_HEALTH_TIMEOUT)
                self._worker_health = health if isinstance(health, dict) else {}
            except TmdbError:
                # Unreachable health endpoint: let the real request surface the
                # network error instead of silently switching transports.
                self._worker_health = {}
            self._worker_health_at = time.time()
        if local_token and self._worker_health.get("token_configured") is False:
            logger.info("Worker has no TMDB_TOKEN secret; falling back to direct TMDB.")
            return None, local_token
        return proxy, None

    def has_token(self) -> bool:
        return bool(self.get_token() or self.get_proxy_url())

    def verify_token(self, token: str, timeout: Optional[float] = None) -> Dict[str, Any]:
        return _verify_token(token, timeout=timeout)

    def verify_worker(self, url: str, timeout: Optional[float] = None) -> Dict[str, Any]:
        data = _verify_worker(url, timeout=timeout)
        # A successful UI check of the saved Worker URL is fresher than the
        # cached 60-second health result used by the fallback decision.
        if _normalize_proxy_url(url) == self.get_proxy_url():
            self._worker_health = data
            self._worker_health_at = time.time()
        return data

    # -- endpoints & URLs --
    def search_url(self) -> str:
        return _search_url(self.get_proxy_url())

    def details_url(self, tmdb_id: int) -> str:
        return _details_url(tmdb_id, self.get_proxy_url())

    def photo_url(self, profile_path: Optional[str]) -> Optional[str]:
        return _photo_url(profile_path, self.get_proxy_url())

    def thumbnail_dir(self) -> str:
        """The photo-thumbnail store owned by this client's photo directory."""
        return os.path.join(self.photo_dir, THUMB_DIRNAME)

    def download_photo(
        self,
        profile_path: Optional[str],
        photo_dir: Optional[str] = None,
        tmdb_id: Optional[int] = None,
        is_thumb: bool = False,
    ) -> Optional[str]:
        target_dir = photo_dir or (self.thumbnail_dir() if is_thumb else self.photo_dir)
        return _download_photo(profile_path, photo_dir=target_dir, tmdb_id=tmdb_id, proxy_url=self.get_proxy_url())

    # -- network lookups --
    def search_person(
        self,
        query: str,
        token: Optional[str] = None,
        page: int = 1,
        timeout: Optional[float] = None,
        existing_heroines: Optional[Dict[str, Dict[str, Any]]] = None,
    ) -> List[Dict[str, Any]]:
        proxy, tok = self._network_target(token)
        return _search_person_with_fallback(
            query,
            tok,
            page=page,
            proxy_url=proxy,
            cache=self.cache,
            timeout=timeout,
            existing_heroines=existing_heroines,
        )

    def get_person_details(self, tmdb_id: int, token: Optional[str] = None) -> Dict[str, Any]:
        proxy, tok = self._network_target(token)
        return _get_person_details(tmdb_id, tok, proxy)

    def search_or_lookup(
        self,
        query: str,
        token: Optional[str] = None,
        female_only: bool = True,
        indian_preference: bool = False,
        existing_heroines: Optional[Dict[str, Dict[str, Any]]] = None,
    ) -> List[Dict[str, Any]]:
        proxy, tok = self._network_target(token)
        return _search_or_lookup_person(
            query=query,
            token=tok,
            proxy_url=proxy,
            female_only=female_only,
            indian_preference=indian_preference,
            existing_heroines=existing_heroines,
            cache=self.cache,
        )

    # -- cache proxy methods for direct caller convenience --
    def find_by_id(self, tmdb_id: int) -> Optional[Dict[str, Any]]:
        if self.cache is not None:
            return self.cache.find_by_id(tmdb_id)
        return None

    def get_by_name(self, name: str) -> Optional[Dict[str, Any]]:
        if self.cache is not None:
            return self.cache.get_by_name(name)
        return None

    def search_prefix(self, prefix: str, limit: int = 8) -> List[Dict[str, Any]]:
        if self.cache is not None:
            return self.cache.search_prefix(prefix, limit=limit)
        return []

    def all_records(self) -> List[Dict[str, Any]]:
        if self.cache is not None:
            return self.cache.all_records()
        return []

    # -- media (movie/tv) methods --
    def search_media(
        self,
        query: str,
        media_type: str = "all",
        page: int = 1,
    ) -> List[Dict[str, Any]]:
        proxy, tok = self._network_target()
        return _search_media(
            query=query,
            token=tok,
            media_type=media_type,
            page=page,
            proxy_url=proxy,
        )

    def get_media_credits(
        self,
        tmdb_id: int,
        media_type: str = "movie",
        female_only: bool = True,
        limit: int = 8,
    ) -> List[Dict[str, Any]]:
        proxy, tok = self._network_target()
        return _get_media_credits(
            tmdb_id=tmdb_id,
            media_type=media_type,
            token=tok,
            female_only=female_only,
            limit=limit,
            proxy_url=proxy,
        )

    def save_movie(self, movie: Dict[str, Any]) -> None:
        if self.cache is not None:
            self.cache.save_movie(movie)

    def find_movie_by_id(self, tmdb_id: int) -> Optional[Dict[str, Any]]:
        if self.cache is not None:
            return self.cache.find_movie_by_id(tmdb_id)
        return None

    def find_movie_by_title(self, title: str, year: Optional[str] = None) -> Optional[Dict[str, Any]]:
        if self.cache is not None:
            return self.cache.find_movie_by_title(title, year=year)
        return None

    def search_cached_movies(self, prefix: str, limit: int = 8) -> List[Dict[str, Any]]:
        if self.cache is not None:
            return self.cache.search_cached_movies(prefix, limit=limit)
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


def get_default_client(data_dir=None) -> TmdbClient:
    """Process-wide fallback client. Prefer passing an explicit client.

    When ``data_dir`` (a ``DataDirectory``) is supplied, the client is built
    against it — one cache per logical store.  With no argument the previous
    behavior is kept: paths resolve from the process-global data directory.
    """
    global _DEFAULT_CLIENT
    if _DEFAULT_CLIENT is None:
        if data_dir is not None:
            _DEFAULT_CLIENT = TmdbClient(
                db_path=str(data_dir.file(CACHE_DB)),
                photo_dir=str(data_dir.file(PHOTO_DIR)),
                settings_path=str(data_dir.file(SETTINGS_NAME)),
            )
        else:
            _DEFAULT_CLIENT = TmdbClient()
    return _DEFAULT_CLIENT
