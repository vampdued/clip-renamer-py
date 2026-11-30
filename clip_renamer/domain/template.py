"""Unified pure naming template engine (single formatter, Filename Budget, zero I/O)."""

from __future__ import annotations

import functools
import os
import re
from collections.abc import Sequence

from clip_renamer.domain.clip import Clip
from clip_renamer.domain.identity import CLIP_ID_LENGTH, is_valid_clip_id, normalize_clip_id

WINDOWS_RESERVED_NAMES: frozenset[str] = frozenset(
    {
        "CON",
        "PRN",
        "AUX",
        "NUL",
        *(f"COM{i}" for i in range(1, 10)),
        *(f"LPT{i}" for i in range(1, 10)),
    }
)

CANONICAL_PATTERN = (
    "{movie:dot}.{year}.{resolution}.{media_format}.{platform}.{standard}.{cast}.{scene:dot}.{clip_id}{ext}"
)
PENDING_CLIP_ID_PLACEHOLDER = "cr_0000000000"

FACTORY_PRESETS: dict[str, str] = {
    "Standard (Default)": CANONICAL_PATTERN,
    "Plex Movie Library": "{movie:space} ({year})/{movie:space} ({year}) - {resolution} {media_format} {scene:space}.{clip_id}{ext}",
    "Jellyfin Scene Collection": "{movie:space} ({year})/{scene:space} [{resolution} {platform} {standard}].{clip_id}{ext}",
    "Compact Cast First": "{cast}.{movie:dot}.{year}.{resolution}.{scene:dot}.{clip_id}{ext}",
}

_TOKEN_RE = re.compile(r"\{([a-zA-Z_]+)(?::([a-zA-Z_]+))?\}")
_ILLEGAL_CHARS_RE = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_DOT_MOD_RE = re.compile(r"[\s_]+")
_SPACE_MOD_RE = re.compile(r"[._]+")
_EMPTY_BRACKETS_RE = re.compile(r"\(\s*\)|\[\s*\]")
_MULTI_DOT_RE = re.compile(r"\.{2,}")
_MULTI_SPACE_RE = re.compile(r"\s{2,}")
_TRAIL_DASH_RE = re.compile(r"\s+-\s*$")
_LEAD_DASH_RE = re.compile(r"^\s*-\s+")
_DOT_SPACE_DOT_RE = re.compile(r"\.\s+\.")
_PATH_SPLIT_RE = re.compile(r"[\\/]")
_CLIP_ID_TOKEN_RE = re.compile(r"\{clip_id(?::[^}]*)?\}")
_EXT_TOKEN_RE = re.compile(r"\{ext(?::[^}]*)?\}")
_MAX_COMPONENT_LEN = 240
_MAX_PATH_LEN = 255


def sanitize_path_component(text: str) -> str:
    """Remove illegal Windows/POSIX filename characters and guard reserved device names."""
    cleaned = _ILLEGAL_CHARS_RE.sub("", text).strip(" .")
    if not cleaned:
        return ""
    stem = cleaned.split(".", 1)[0].upper()
    if stem in WINDOWS_RESERVED_NAMES:
        cleaned = f"_{cleaned}"
    return cleaned


def apply_modifier(value: str, modifier: str | None) -> str:
    if not value or not modifier:
        return value
    mod = modifier.lower()
    if mod == "dot":
        return _DOT_MOD_RE.sub(".", value.strip())
    if mod == "space":
        return _SPACE_MOD_RE.sub(" ", value.strip())
    if mod == "clean":
        return sanitize_path_component(value)
    if mod == "upper":
        return value.upper()
    if mod == "lower":
        return value.lower()
    if mod == "title":
        return value.title()
    return value


def clean_smart_separators(text: str) -> str:
    """Collapse orphaned dots, dashes, empty brackets, and spaces after blank token substitution."""
    out = _EMPTY_BRACKETS_RE.sub("", text)
    out = _MULTI_DOT_RE.sub(".", out)
    out = _MULTI_SPACE_RE.sub(" ", out)
    out = _TRAIL_DASH_RE.sub("", out)
    out = _LEAD_DASH_RE.sub("", out)
    out = _DOT_SPACE_DOT_RE.sub(".", out)
    return out.strip(" .-")


@functools.lru_cache(maxsize=64)
def normalize_pattern(pattern: str) -> str:
    """Guarantee terminal `.{clip_id}{ext}` on the filename component (ADR-0012)."""
    raw = (pattern or CANONICAL_PATTERN).strip()
    if not raw:
        raw = CANONICAL_PATTERN
    parts = _PATH_SPLIT_RE.split(raw)
    folder_parts = [_CLIP_ID_TOKEN_RE.sub("", p) for p in parts[:-1]]
    leaf = _CLIP_ID_TOKEN_RE.sub("", parts[-1])
    leaf = _EXT_TOKEN_RE.sub("", leaf)
    leaf = leaf.rstrip(" .")
    leaf = f"{leaf}.{{clip_id}}{{ext}}" if leaf else "{clip_id}{ext}"
    non_empty_folders = [p.strip() for p in folder_parts if p.strip()]
    return "/".join([*non_empty_folders, leaf])


def format_duration_token(duration_sec: float | None) -> str:
    if duration_sec is None or duration_sec <= 0:
        return ""
    total = round(duration_sec)
    mins, secs = divmod(total, 60)
    hours, mins = divmod(mins, 60)
    if hours:
        return f"{hours}h{mins:02d}m{secs:02d}s"
    return f"{mins}m{secs:02d}s"


class TemplateEngine:
    """Pure, deterministic filename renderer enforcing Filename Budget without mutating Clip IDs."""

    @staticmethod
    def render(
        clip: Clip,
        pattern: str,
        *,
        cast_codes: Sequence[str] | None = None,
        include_media_format: bool = True,
        clip_id_override: str | None = None,
    ) -> str:
        """Render a relative destination path (possibly with subfolders) for a clip.

        Never mints a random Clip ID on preview: if the clip has no valid clip_id and no
        clip_id_override is provided, uses deterministic PENDING_CLIP_ID_PLACEHOLDER.
        """
        norm_pat = normalize_pattern(pattern)
        raw_id = clip_id_override if clip_id_override is not None else clip.clip_id
        effective_id = (
            normalize_clip_id(raw_id) if raw_id and is_valid_clip_id(raw_id) else None
        ) or PENDING_CLIP_ID_PLACEHOLDER

        codes = list(cast_codes) if cast_codes is not None else list(clip.cast)
        cast_str = "".join(sanitize_path_component(c) for c in codes if c)
        media_fmt = clip.media_format if include_media_format else ""
        ext = clip.ext or ".mp4"
        if not ext.startswith("."):
            ext = f".{ext}"

        tokens: dict[str, str] = {
            "movie": clip.movie_title,
            "year": str(clip.year) if clip.year is not None else "",
            "resolution": clip.resolution,
            "res": clip.resolution,
            "platform": clip.platform,
            "standard": clip.standard,
            "cast": cast_str,
            "scene": clip.scene_tag,
            "scene_tag": clip.scene_tag,
            "media_format": media_fmt,
            "format": media_fmt,
            "duration": format_duration_token(clip.duration_sec),
            "clip_id": effective_id,
            "ext": ext,
        }

        def _subst(match: re.Match[str]) -> str:
            key = match.group(1).lower()
            mod = match.group(2)
            if key == "clip_id":
                return effective_id
            if key == "ext":
                return ext
            val = tokens.get(key, "")
            return apply_modifier(val, mod)

        segments = norm_pat.split("/")
        rendered_folders: list[str] = []
        for folder in segments[:-1]:
            sub = clean_smart_separators(_TOKEN_RE.sub(_subst, folder))
            sub = sanitize_path_component(sub)
            if sub:
                rendered_folders.append(sub[:_MAX_COMPONENT_LEN])

        leaf_pat = segments[-1]
        # Render human-readable prefix before .{clip_id}{ext}
        prefix_pat = leaf_pat.replace(".{clip_id}{ext}", "").replace("{clip_id}{ext}", "")
        human_prefix = clean_smart_separators(_TOKEN_RE.sub(_subst, prefix_pat))
        human_prefix = sanitize_path_component(human_prefix)

        # Enforce Filename Budget: reserve 1 (dot) + CLIP_ID_LENGTH (13) + len(ext)
        budget_reserved = 1 + CLIP_ID_LENGTH + len(ext)
        max_human = max(0, _MAX_COMPONENT_LEN - budget_reserved)
        if len(human_prefix) > max_human:
            human_prefix = human_prefix[:max_human].rstrip(" .-")

        leaf = f"{human_prefix}.{effective_id}{ext}" if human_prefix else f"{effective_id}{ext}"
        return os.path.join(*rendered_folders, leaf) if rendered_folders else leaf

    @staticmethod
    def exceeds_path_budget(directory: str, relative_target: str, max_path: int = _MAX_PATH_LEN) -> bool:
        full_path = os.path.join(directory, relative_target) if directory else relative_target
        return len(full_path) > max_path
