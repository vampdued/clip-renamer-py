"""template_engine.py — Headless template engine for video clip naming and directory structuring."""

from __future__ import annotations

import os
import re
from typing import Any, Dict, List, Optional, Set, Union

import clip_identity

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

CANONICAL_PATTERN = "{movie:dot}.{year}.{resolution}.{source}.{media_format}.{scene:dot}.{clip_id}{ext}"

#: The identity token. It is appended to the filename stem, always last, and
#: never obeys a casing modifier.
CLIP_ID_TOKEN = "{clip_id}"

#: Matches ``{clip_id}`` with any (ignored) casing modifier.
_CLIP_ID_TOKEN_RE = re.compile(r"\{clip_id(?::[a-zA-Z0-9_]+)?\}", re.IGNORECASE)

FACTORY_PRESETS: Dict[str, str] = {
    "Canonical (Default)": CANONICAL_PATTERN,
    "Plex Movie Library": "{movie:space} ({year})/{movie:space} ({year}) - {scene:space} [{resolution} {source}].{clip_id}{ext}",
    "Jellyfin Scene Collection": "{movie:space} ({year})/{movie:dot}.{year}.{resolution}.{scene:dot}.{clip_id}{ext}",
    "Scene-First": "{scene:space} - {movie:space} ({year}) [{resolution}].{clip_id}{ext}",
    "Clean Space": "{movie:space} ({year}) - {scene:space} [{resolution}].{clip_id}{ext}",
}


class TemplatePersistenceError(Exception):
    """The single template-preset writer refused the write."""


def persist_custom_presets(settings_path: Union[str, "os.PathLike[str]"], presets: Dict[str, str]) -> None:
    """Single choke point for ALL custom-preset persistence (F-009).

    Every template writer — the control plane's agent add/edit path, its
    rollback/remove path, and the GUI's template dialog — must funnel
    through here: load settings, replace ONLY ``custom_naming_presets`` (a
    defensive diff proves no other settings key changed), save atomically
    (``SettingsStore`` does tmp -> os.replace). Raises
    :class:`TemplatePersistenceError` when the guard trips or the save fails.

    Staleness checking is NOT this function's job: the agent path layers its
    SHA-256 revision check on top before calling; the GUI owns its own UX
    contract. The residual cross-process race (two writers interleaving
    between load and save) is documented at the callers, not hidden.
    """
    from settings_store import SettingsStore  # local import: settings_store must never import template_engine

    store = SettingsStore(str(settings_path))
    cfg = store.load()
    before_settings = cfg.to_dict()
    cfg.custom_naming_presets = dict(presets)
    after_settings = cfg.to_dict()
    if {k: v for k, v in after_settings.items() if k != "custom_naming_presets"} != {
        k: v for k, v in before_settings.items() if k != "custom_naming_presets"
    }:
        # Defensive; unreachable via the callers above (only the presets dict
        # is reassigned), but the guard is the point: settings stay GUI-only,
        # and this function proves it on every write.
        raise TemplatePersistenceError(
            "template: internal guard tripped — the write touched settings beyond "
            "custom_naming_presets; refusing to save."
        )
    if not store.save(cfg):
        raise TemplatePersistenceError("template: the settings write failed.")


def _split_pattern(pattern: str) -> tuple[str, str]:
    """Split a pattern into its directory prefix and its filename component."""
    match = re.match(r"^(.*[/\\])([^/\\]*)$", pattern, re.DOTALL)
    if match:
        return match.group(1), match.group(2)
    return "", pattern


def normalize_pattern(pattern: Optional[str]) -> str:
    """Return the effective pattern with exactly one trailing ``{clip_id}``.

    The identity guarantee must survive a hand-written template. Every
    ``{clip_id}`` token is removed first — from subfolders too, since the ID is
    never a directory name — and one plain token is inserted immediately before
    ``{ext}`` in the filename component. A casing modifier is discarded with the
    token, so ``{clip_id:upper}`` cannot break the lowercase contract.

    This is applied to the effective pattern before rendering, so the template
    preview shows exactly the enforced suffix that execution will use.
    """
    if not pattern:
        pattern = CANONICAL_PATTERN
    directory, filename = _split_pattern(pattern)
    directory = _CLIP_ID_TOKEN_RE.sub("", directory)
    # Dropping an ID that was (wrongly) used as a folder can leave a stray
    # separator or a doubled one; the ID belongs only in the filename.
    directory = re.sub(r"([/\\])\1+", r"\1", directory)
    if directory in ("/", "\\"):
        directory = ""
    filename = _CLIP_ID_TOKEN_RE.sub("", filename)
    # A removed token can leave adjacent literal dots behind; the enforced
    # suffix must sit on a single separator.
    filename = re.sub(r"\.{2,}", ".", filename)

    if "{ext}" in filename:
        # ``{ext}`` is the extension placeholder and must stay terminal, even
        # if a hand-written template put another token after it. Move any such
        # tail before the extension, then the ID immediately before it.
        head, _, tail = filename.partition("{ext}")
        stem = re.sub(r"\.{2,}", ".", f"{head}{tail.replace('{ext}', '')}")
        insert = "" if stem == "" or stem.endswith(".") else "."
        filename = f"{stem}{insert}{CLIP_ID_TOKEN}{{ext}}"
    else:
        # No extension placeholder: protect a literal extension when present
        # (``{movie}.mkv``), so the ID lands in the stem rather than becoming
        # the extension itself.
        literal_ext = re.search(r"\.[A-Za-z0-9]{1,6}$", filename)
        if literal_ext:
            stem = re.sub(r"\.{2,}", ".", filename[: literal_ext.start()])
            insert = "" if stem == "" or stem.endswith(".") else "."
            filename = f"{stem}{insert}{CLIP_ID_TOKEN}{literal_ext.group(0)}"
        elif filename == "":
            filename = CLIP_ID_TOKEN
        else:
            filename = f"{filename}.{CLIP_ID_TOKEN}"
    return f"{directory}{filename}"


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
        clip_id: str = "",
    ) -> str:
        """
        Renders a template pattern with video metadata tokens.
        Ensures smart separator collapse and Windows safety.

        The effective pattern is normalised so the Clip ID is the last
        dot-separated stem token. An empty/unknown ``clip_id`` is minted here
        rather than emitting a filename without identity; callers that own a
        Clip Record pass its ID so previews stay stable.
        """
        pattern = normalize_pattern(pattern)

        # Normalize year
        year_str = str(year) if year else ""

        # Normalize heroine codes. No assignment is empty, not a placeholder:
        # the smart separator cleaner removes the dangling separator.
        if isinstance(heroine_codes, list):
            heroine_str = "".join(heroine_codes) if heroine_codes else ""
        else:
            heroine_str = str(heroine_codes) if heroine_codes else ""

        # Normalize extension
        ext_clean = ext if ext.startswith(".") else (f".{ext}" if ext else "")

        # The ID is always canonical and always present.
        effective_clip_id = clip_identity.normalize_clip_id(clip_id) or clip_identity.mint_clip_id()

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
            "clip_id": effective_clip_id,
            "ext": ext_clean,
        }

        # Token replacement regex: {name} or {name:modifier}
        token_pattern = re.compile(r'\{([a-zA-Z0-9_]+)(?::([a-zA-Z0-9_]+))?\}')

        def _replacer(match: re.Match) -> str:
            raw_token = match.group(1).lower()
            modifier = match.group(2)
            val = values.get(raw_token, "")
            if raw_token == "clip_id":
                # Identity is opaque: casing modifiers never touch it.
                return val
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
