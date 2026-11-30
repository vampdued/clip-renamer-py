"""HTTP transport adapter for GitHub Releases update checking and verified asset downloads."""

from __future__ import annotations

import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

from clip_renamer.core.errors import ExternalServiceError
from clip_renamer.core.updater import RELEASES_API_URL
from clip_renamer.version import APP_VERSION


class HttpUpdateTransport:
    """Requests-based GitHub Releases adapter with streaming progress and cooperative cancellation."""

    def __init__(self, *, api_url: str = RELEASES_API_URL, timeout_s: float = 15.0) -> None:
        self._api_url = api_url
        self._timeout_s = timeout_s
        self._headers = {
            "Accept": "application/vnd.github+json",
            "User-Agent": f"ClipRenamer/{APP_VERSION}",
        }

    def fetch_latest_release(self) -> dict[str, Any]:
        import requests

        try:
            resp = requests.get(self._api_url, headers=self._headers, timeout=self._timeout_s)
        except requests.RequestException as exc:
            raise ExternalServiceError(f"Unable to reach GitHub Releases: {exc}") from exc

        if resp.status_code in (403, 429) and resp.headers.get("X-RateLimit-Remaining") == "0":
            raise ExternalServiceError(
                "GitHub API rate limit reached. Try again later or open Releases in your browser."
            )
        if resp.status_code >= 400:
            raise ExternalServiceError(f"GitHub Releases returned HTTP {resp.status_code}.")

        try:
            payload = resp.json()
        except ValueError as exc:
            raise ExternalServiceError(f"Invalid GitHub Releases JSON payload: {exc}") from exc
        if not isinstance(payload, dict):
            raise ExternalServiceError("Unexpected GitHub Releases response format.")
        return payload

    def fetch_text(self, url: str) -> str:
        import requests

        try:
            resp = requests.get(url, headers={"User-Agent": self._headers["User-Agent"]}, timeout=self._timeout_s)
        except requests.RequestException as exc:
            raise ExternalServiceError(f"Unable to download release checksums: {exc}") from exc
        if resp.status_code >= 400:
            raise ExternalServiceError(f"Failed to download checksums (HTTP {resp.status_code}).")
        return resp.text

    def download_file(
        self,
        url: str,
        dest_path: Path,
        *,
        on_progress: Callable[[int, int], None] | None = None,
        cancel_event: threading.Event | None = None,
    ) -> Path:
        import requests

        dest_path.parent.mkdir(parents=True, exist_ok=True)
        try:
            with requests.get(
                url,
                headers={"User-Agent": self._headers["User-Agent"]},
                stream=True,
                timeout=max(30.0, self._timeout_s),
            ) as resp:
                if resp.status_code >= 400:
                    raise ExternalServiceError(f"Download failed with HTTP {resp.status_code}.")
                total = int(resp.headers.get("Content-Length") or 0)
                downloaded = 0
                with dest_path.open("wb") as fh:
                    for chunk in resp.iter_content(chunk_size=128 * 1024):
                        if cancel_event is not None and cancel_event.is_set():
                            raise ExternalServiceError("Update download cancelled.")
                        if not chunk:
                            continue
                        fh.write(chunk)
                        downloaded += len(chunk)
                        if on_progress is not None:
                            on_progress(downloaded, total)
        except ExternalServiceError:
            raise
        except requests.RequestException as exc:
            raise ExternalServiceError(f"Download interrupted: {exc}") from exc
        return dest_path
