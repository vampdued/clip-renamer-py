"""template_engine.py — Headless template engine for video clip naming and directory structuring."""

from __future__ import annotations

import os
import re
from typing import Any, Dict, List, Optional, Set, Union

WINDOWS_RESERVED_NAMES: Set[str] = {
    "CON",
    "PRN",
    "AUX",
    "NUL",
    "COM1",
    "COM2",
    "COM3",
    "COM4",
    "COM5",
    "COM6",
    "COM7",
    "COM8",
    "COM9",
    "LPT1",
    "LPT2",
    "LPT3",
    "LPT4",
    "LPT5",
    "LPT6",
    "LPT7",
    "LPT8",
    "LPT9",
}

CANONICAL_PATTERN = "{movie:dot}.{year}.{resolution}.{source}.{heroines}.{scene:dot}.{media_format}{ext}"

FACTORY_PRESETS: Dict[str, str] = {
    "Canonical (Default)": "{movie:dot}.{year}.{resolution}.{source}.{heroines}.{scene:dot}.{media_format}{ext}",
    "Plex Movie Library": "{movie:space} ({year})/{movie:space} ({year}) - {scene:space} [{resolution} {source} {heroines}]{ext}",
    "Jellyfin Scene Collection": "{movie:space} ({year})/{movie:dot}.{year}.{resolution}.{heroines}.{scene:dot}{ext}",
    "Scene-First": "{scene:space} - {movie:space} ({year}) [{resolution} - {heroines}]{ext}",
    "Clean Space": "{movie:space} ({year}) - {heroines} - {scene:space} [{resolution}]{ext}",
}

TOKEN_DESCRIPTIONS: Dict[str, str] = {
    "{movie}": "Movie or series title",
    "{year}": "Release year (e.g. 2024)",
    "{resolution}": "Video resolution (e.g. 2160p, 1080p)",
    "{source}": "Media source (e.g. NF, AMZN)",
    "{heroines}": "Matched heroine codes (e.g. HN26, TMDB53975)",
    "{scene}": "Scene tag or title",
    "{media_format}": "HDR format (e.g. DOVI, HDR10+)",
    "{ext}": "File extension (e.g. .mkv)",
}


def sanitize_path_component(name: str) -> str:
    """Sanitizes an individual file or directory name against Windows restrictions."""
    # Strip illegal characters for Windows filenames
    cleaned = re.sub(r'[<>:"|?*]', '', name)
    # Strip leading/trailing whitespace and dots from component
    cleaned = cleaned.strip(' .')
    # Guard reserved Windows names
    upper_base = cleaned.upper()
    if upper_base in WINDOWS_RESERVED_NAMES:
        cleaned = f"_{cleaned}"
    return cleaned


def apply_modifier(val: str, modifier: Optional[str]) -> str:
    """Applies a formatting modifier to a token value."""
    if not val:
        return ""
    if not modifier:
        return val

    mod = modifier.lower()
    if mod == "dot":
        # Replace spaces/underscores with dots and collapse
        res = re.sub(r'[\s_]+', '.', val.strip())
        return re.sub(r'\.{2,}', '.', res)
    elif mod == "space":
        # Replace dots/underscores with spaces and collapse
        res = re.sub(r'[\._]+', ' ', val.strip())
        return re.sub(r'\s{2,}', ' ', res)
    elif mod == "clean":
        return re.sub(r'[<>:"|?*]', '', val).strip()
    elif mod == "upper":
        return val.upper()
    elif mod == "lower":
        return val.lower()
    elif mod == "title":
        return val.title()

    return val


def clean_smart_separators(text: str) -> str:
    """
    Cleans up duplicate separators, dangling punctuation, and empty brackets
    caused by omitted/empty optional tokens.
    """
    # 1. Normalize path slashes to forward slashes for uniform processing
    parts = re.split(r'[/\\]', text)
    cleaned_parts = []

    for part in parts:
        p = part
        # Collapse multiple dots: '..' -> '.'
        p = re.sub(r'\.{2,}', '.', p)
        # Collapse multiple hyphens/spaces: ' -  - ' -> ' - '
        p = re.sub(r'(\s*-\s*){2,}', ' - ', p)
        # Collapse multiple spaces
        p = re.sub(r'[ \t]{2,}', ' ', p)
        # Remove empty brackets: '[]', '()', '{}'
        p = re.sub(r'\[\s*\]|\(\s*\)|\{\s*\}', '', p)
        # Remove dangling dash before extension or at end: 'foo - .mkv' -> 'foo.mkv'
        p = re.sub(r'\s*-\s*(?=\.[a-zA-Z0-9]+$)', '', p)
        p = re.sub(r'\s*-\s*$', '', p)
        # Remove dangling dot before extension: 'foo..mkv' -> 'foo.mkv'
        p = re.sub(r'\.+(?=\.[a-zA-Z0-9]+$)', '', p)
        # Clean leading/trailing spaces in component
        p = p.strip()
        cleaned_parts.append(p)

    return "/".join(cleaned_parts)


class TemplateEngine:
    """Headless engine for rendering dynamic naming and subfolder patterns."""

    @staticmethod
    def render(
        pattern: str,
        movie: str = "",
        year: Any = "",
        resolution: str = "",
        source: str = "",
        heroine_codes: Union[List[str], str] = "",
        scene_tag: str = "",
        ext: str = ".mkv",
        media_format: str = "",
        duration: str = "",
    ) -> str:
        """
        Renders a template pattern with video metadata tokens.
        Ensures smart separator collapse and Windows safety.
        """
        if not pattern:
            pattern = CANONICAL_PATTERN

        # Normalize year
        year_str = str(year) if year else ""

        # Normalize heroine codes
        if isinstance(heroine_codes, list):
            heroine_str = "".join(heroine_codes) if heroine_codes else "HN0"
        else:
            heroine_str = str(heroine_codes) if heroine_codes else "HN0"

        # Normalize extension
        ext_clean = ext if ext.startswith(".") else (f".{ext}" if ext else "")

        # Value dictionary mapping aliases
        values: Dict[str, str] = {
            "movie": (movie or "").strip(),
            "year": year_str.strip(),
            "resolution": (resolution or "").strip(),
            "res": (resolution or "").strip(),
            "source": (source or "").strip(),
            "heroines": heroine_str.strip(),
            "heroine": heroine_str.strip(),
            "scene": (scene_tag or "").strip(),
            "scene_tag": (scene_tag or "").strip(),
            "media_format": (media_format or "").strip(),
            "format": (media_format or "").strip(),
            "duration": (duration or "").strip(),
            "ext": ext_clean,
        }

        # Token replacement regex: {name} or {name:modifier}
        token_pattern = re.compile(r'\{([a-zA-Z0-9_]+)(?::([a-zA-Z0-9_]+))?\}')

        def _replacer(match: re.Match) -> str:
            raw_token = match.group(1).lower()
            modifier = match.group(2)
            val = values.get(raw_token, "")
            return apply_modifier(val, modifier)

        rendered = token_pattern.sub(_replacer, pattern)

        # Apply smart separator collapse
        cleaned = clean_smart_separators(rendered)

        # Sanitize path components (both directory parts and filename)
        parts = re.split(r'[/\\]', cleaned)
        sanitized_parts = []
        for i, part in enumerate(parts):
            if i == len(parts) - 1:
                # Last component is filename: split ext before sanitizing base
                base, e = os.path.splitext(part)
                clean_base = sanitize_path_component(base)
                sanitized_parts.append(f"{clean_base}{e}" if clean_base else part)
            else:
                # Directory component
                clean_dir = sanitize_path_component(part)
                if clean_dir:
                    sanitized_parts.append(clean_dir)

        final_path = os.path.join(*sanitized_parts) if sanitized_parts else cleaned
        return final_path

    @staticmethod
    def get_presets() -> Dict[str, str]:
        """Returns default factory presets."""
        return dict(FACTORY_PRESETS)
