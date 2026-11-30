"""Centralized UX copy formatting, human status labels, pluralization, and error translation (0 Qt)."""

from __future__ import annotations

from datetime import datetime

PLAN_STATUS_LABELS: dict[str, str] = {
    "will-rename": "Ready",
    "unchanged": "Unchanged",
    "exists": "Already exists",
    "duplicate-name": "Duplicate name",
    "missing": "Missing",
    "path-too-long": "Path too long",
}

JOURNAL_KIND_LABELS: dict[str, str] = {
    "clip_edit": "Edit",
    "workspace_clips": "Workspace",
    "rename_batch": "Rename",
    "catalog_edit": "Cast",
}

JOURNAL_STATE_LABELS: dict[str, str] = {
    "applied": "Applied",
    "partial": "Partial",
    "undone": "Undone",
}

ACTOR_LABELS: dict[str, str] = {
    "gui": "App",
    "cli": "CLI",
    "mcp": "AI Copilot",
}

CLIENT_LABELS: dict[str, str] = {
    "claude": "Claude Desktop",
    "cursor": "Cursor",
    "opencode": "OpenCode",
    "vscode": "VS Code",
}

LANE_LABELS: dict[str, str] = {
    "probe": "Media scan",
    "tmdb_movie": "TMDB lookup",
}


def plural(count: int, singular: str, plural_form: str | None = None) -> str:
    word = singular if count == 1 else (plural_form or f"{singular}s")
    return f"{count} {word}"


def format_plan_status(status: str) -> str:
    return PLAN_STATUS_LABELS.get(status, status)


def format_journal_kind(kind: str) -> str:
    return JOURNAL_KIND_LABELS.get(kind, kind)


def format_journal_state(state: str) -> str:
    return JOURNAL_STATE_LABELS.get(state, state)


def format_actor(actor: str) -> str:
    return ACTOR_LABELS.get(actor, actor)


def format_client_names(keys: list[str]) -> str:
    return ", ".join(CLIENT_LABELS.get(k, k) for k in keys)


def format_lane_error(lane: str, error: str) -> str:
    label = LANE_LABELS.get(lane, lane.replace("_", " ").title())
    return f"{label} failed: {humanize_error(error)}"


def format_local_timestamp(iso_str: str) -> str:
    """Format an ISO-8601 UTC string (e.g. 2026-11-29T19:33:10Z) into readable local time."""
    raw = iso_str.strip()
    if not raw:
        return ""
    try:
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00")).astimezone()
        hour = dt.strftime("%I").lstrip("0") or "12"
        return f"{dt.strftime('%b')} {dt.day}, {dt.year} · {hour}:{dt.strftime('%M %p')}"
    except ValueError:
        return raw


def format_duration(seconds: float | None) -> str:
    """Format duration in seconds into concise MM:SS or H:MM:SS display copy."""
    if seconds is None or seconds < 0:
        return "\u2014"
    total = round(seconds)
    hours, rem = divmod(total, 3600)
    minutes, secs = divmod(rem, 60)
    if hours > 0:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    return f"{minutes:02d}:{secs:02d}"


def format_file_size(size_bytes: int | None) -> str:
    """Format a byte count cleanly into KB, MB, or GB."""
    if size_bytes is None or size_bytes < 0:
        return "\u2014"
    if size_bytes < 1024:
        return f"{size_bytes} B"
    kb = size_bytes / 1024.0
    if kb < 1024.0:
        return f"{kb:.0f} KB"
    mb = kb / 1024.0
    if mb < 1024.0:
        return f"{mb:.1f} MB"
    gb = mb / 1024.0
    return f"{gb:.2f} GB"


def humanize_error(exc_or_msg: Exception | str) -> str:
    """Translate raw domain/validation messages into calm, actionable user copy."""
    text = str(exc_or_msg).strip()
    if text.startswith("year:"):
        return "Enter a valid 4-digit release year (1888\u20132150)."
    if text.startswith("resolution:"):
        return "Use a standard resolution such as 1080p, 2160p, or 4K."
    if text.startswith("media_format:"):
        return "Choose a supported format: DOVI, HDR10+, HDR10, HLG, or SDR."
    if text.startswith("duration_sec:"):
        return "Duration must be a positive number of seconds."
    return text
