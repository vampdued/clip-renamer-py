"""Thread-safe TMDB HTTP & Cloudflare Worker Gateway adapter with OS keyring credential storage."""

from __future__ import annotations

import contextlib
import threading
import time
from typing import Any

from clip_renamer.core.errors import ExternalServiceError

KEYRING_SERVICE = "clip-renamer"
KEYRING_ACCOUNT = "tmdb"
TMDB_API_BASE = "https://api.themoviedb.org/3"
TMDB_IMAGE_BASE = "https://image.tmdb.org/t/p"
_RETRY_STATUSES = frozenset({429, 502, 503, 504})


def get_keyring_token() -> str:
    try:
        import keyring

        return str(keyring.get_password(KEYRING_SERVICE, KEYRING_ACCOUNT) or "").strip()
    except Exception:
        return ""


def save_keyring_token(token: str) -> None:
    import keyring

    clean = token.strip()
    if clean:
        keyring.set_password(KEYRING_SERVICE, KEYRING_ACCOUNT, clean)
    else:
        with contextlib.suppress(Exception):
            keyring.delete_password(KEYRING_SERVICE, KEYRING_ACCOUNT)


class HttpTmdbTransport:
    """Thread-safe TmdbTransport supporting direct TMDB and transparent Cloudflare Worker gateway (ADR-0010)."""

    def __init__(self, *, proxy_url: str = "", token: str | None = None, timeout_s: float = 12.0) -> None:
        self._lock = threading.RLock()
        self._proxy_url = proxy_url.strip().rstrip("/")
        self._token = token
        self._timeout_s = timeout_s
        self._worker_health: dict[str, Any] | None = None
        self._local = threading.local()

    def _session(self) -> Any:
        import requests

        sess = getattr(self._local, "session", None)
        if sess is None:
            sess = requests.Session()
            self._local.session = sess
        return sess

    def _reset_session(self) -> None:
        sess = getattr(self._local, "session", None)
        if sess is not None:
            with contextlib.suppress(Exception):
                sess.close()
            self._local.session = None

    def set_proxy_url(self, url: str) -> None:
        with self._lock:
            self._proxy_url = url.strip().rstrip("/")
            self._worker_health = None

    def _resolve_token(self) -> str:
        with self._lock:
            return self._token if self._token is not None else get_keyring_token()

    def has_credentials(self) -> bool:
        with self._lock:
            return bool(self._proxy_url or self._resolve_token())

    def _check_worker_health(self, proxy_url: str) -> dict[str, Any]:
        try:
            resp = self._session().get(f"{proxy_url}/health", timeout=5.0)
            if resp.status_code == 200:
                data = resp.json()
                if isinstance(data, dict):
                    return data
        except Exception:
            pass
        return {"ok": False, "has_token": False}

    def _target(self) -> tuple[str, dict[str, str], bool]:
        with self._lock:
            proxy = self._proxy_url
            health = self._worker_health
        if proxy:
            if health is None:
                health = self._check_worker_health(proxy)
                with self._lock:
                    if self._proxy_url == proxy:
                        self._worker_health = health
            if health.get("has_token"):
                return f"{proxy}/proxy", {"Accept": "application/json"}, True
            token = self._resolve_token()
            if not token:
                raise ExternalServiceError(
                    "Cloudflare Worker has no TMDB_TOKEN secret and no local token is configured."
                )
            return TMDB_API_BASE, {"Authorization": f"Bearer {token}", "Accept": "application/json"}, False
        token = self._resolve_token()
        if not token:
            raise ExternalServiceError("Add your TMDB token in Tools → TMDB Credentials to look up movies and cast.")
        return TMDB_API_BASE, {"Authorization": f"Bearer {token}", "Accept": "application/json"}, False

    def get_json(self, path: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        base, headers, via_worker = self._target()
        clean_path = path if path.startswith("/") else f"/{path}"
        url = f"{base}{clean_path}"
        last_err: Exception | None = None

        for attempt in range(3):
            sess = self._session()
            try:
                resp = sess.get(url, headers=headers, params=params, timeout=self._timeout_s)
            except Exception as exc:
                last_err = exc
                self._reset_session()
                if attempt < 2:
                    time.sleep(0.4 * (attempt + 1))
                    continue
                raise ExternalServiceError(f"TMDB network error: {exc}") from exc

            if resp.status_code == 200:
                data = resp.json()
                return data if isinstance(data, dict) else {}
            if resp.status_code == 401:
                raise ExternalServiceError("TMDB rejected your token (401). Check it in Tools → TMDB Credentials.")
            if resp.status_code == 503 and via_worker:
                raise ExternalServiceError(
                    "Your TMDB proxy is missing its server token. Check your Cloudflare Worker secret or add a local token."
                )
            if resp.status_code in _RETRY_STATUSES and attempt < 2:
                retry_after = min(3.0, float(resp.headers.get("Retry-After", "1") or "1"))
                time.sleep(retry_after)
                continue
            raise ExternalServiceError(f"TMDB HTTP {resp.status_code}: {resp.text[:200]}")

        raise ExternalServiceError(f"TMDB request failed: {last_err}")

    def download_image(self, image_path: str, size: str = "w185") -> bytes | None:
        clean = image_path if image_path.startswith("/") else f"/{image_path}"
        with self._lock:
            proxy = self._proxy_url
        url = f"{proxy}/image/{size}{clean}" if proxy else f"{TMDB_IMAGE_BASE}/{size}{clean}"
        try:
            resp = self._session().get(url, timeout=self._timeout_s)
            return resp.content if resp.status_code == 200 else None
        except Exception:
            return None
