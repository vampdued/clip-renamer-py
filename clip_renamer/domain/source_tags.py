"""source_tags.py — Independent Platform and Standard vocabularies (canonical tokens, aliases, pickers)."""

from __future__ import annotations

from collections.abc import Callable, Iterable

# Display order: streaming platforms first (YouTube + Indian OTT + global OTT).
PLATFORM_TAGS: tuple[str, ...] = (
    "YT",
    "JHS",
    "ZEE5",
    "SLIV",
    "JC",
    "MX",
    "SUNNXT",
    "AMZN",
    "NF",
    "DSNP",
    "ATVP",
)

# Release / capture standards.
STANDARD_TAGS: tuple[str, ...] = (
    "WEB-DL",
    "WEBRip",
    "HDRip",
    "BluRay",
    "BDREMUX",
    "DVDRip",
    "PreDVD",
    "HDCAM",
    "DVDScr",
    "HDTV",
)

_PLATFORM_ALIAS_INPUTS: dict[str, tuple[str, ...]] = {
    "YT": ("yt", "youtube"),
    "JHS": ("jhs", "hotstar", "jiohotstar"),
    "ZEE5": ("zee5",),
    "SLIV": ("sliv", "sonyliv"),
    "JC": ("jc", "jiocinema"),
    "MX": ("mx", "mxplayer"),
    "SUNNXT": ("sunnxt", "sun nxt"),
    "AMZN": ("amzn", "prime", "primevideo"),
    "NF": ("nf", "netflix"),
    "DSNP": ("dsnp", "disney", "disneyplus"),
    "ATVP": ("atvp", "appletv"),
}

_STANDARD_ALIAS_INPUTS: dict[str, tuple[str, ...]] = {
    "WEB-DL": ("webdl", "web-dl", "WEB.DL"),
    "WEBRip": ("webrip", "web-rip"),
    "HDRip": ("hdrip",),
    "BluRay": ("bluray", "blu-ray"),
    "BDREMUX": ("bdremux", "bd remux", "bd.remux", "remux"),
    "DVDRip": ("dvdrip",),
    "PreDVD": ("predvd", "pre-dvd", "pdvd"),
    "HDCAM": ("hdcam",),
    "DVDScr": ("dvdscr",),
    "HDTV": ("hdtv",),
}


def _alias_key(value: str) -> str:
    """Fold a spelling to its lookup key: lower-case, without spaces, dots or hyphens."""
    return "".join(ch for ch in value.strip().lower() if ch not in " .-_")


def _build_aliases(mapping: dict[str, tuple[str, ...]]) -> dict[str, str]:
    aliases: dict[str, str] = {}
    for canonical, spellings in mapping.items():
        aliases[_alias_key(canonical)] = canonical
        for spelling in spellings:
            aliases[_alias_key(spelling)] = canonical
    return aliases


PLATFORM_ALIASES: dict[str, str] = _build_aliases(_PLATFORM_ALIAS_INPUTS)
STANDARD_ALIASES: dict[str, str] = _build_aliases(_STANDARD_ALIAS_INPUTS)

PROJECT_GROUP_LIMIT = 20

__all__ = [
    "PLATFORM_ALIASES",
    "PLATFORM_TAGS",
    "PROJECT_GROUP_LIMIT",
    "STANDARD_ALIASES",
    "STANDARD_TAGS",
    "normalize_platform",
    "normalize_standard",
    "platform_menu_tags",
    "standard_menu_tags",
]


def _normalize_tag(value: str | None, aliases: dict[str, str]) -> str:
    if value is None:
        return ""
    text = str(value).strip()
    if not text:
        return ""
    canonical = aliases.get(_alias_key(text))
    return canonical if canonical is not None else text.upper()


def normalize_platform(value: str | None) -> str:
    """Return the canonical Platform token (e.g. YT, JHS, NF, AMZN) or uppercased custom text."""
    return _normalize_tag(value, PLATFORM_ALIASES)


def normalize_standard(value: str | None) -> str:
    """Return the canonical Standard token (e.g. WEB-DL, BluRay) or uppercased custom text."""
    return _normalize_tag(value, STANDARD_ALIASES)


def _menu_tags(
    builtins: tuple[str, ...],
    normalizer: Callable[[str | None], str],
    project_tags: Iterable[str | None] = (),
) -> tuple[list[str], list[str]]:
    seen = {tag.lower() for tag in builtins}
    extras: list[str] = []
    for raw in project_tags or ():
        tag = normalizer(raw)
        if not tag or tag.lower() in seen:
            continue
        seen.add(tag.lower())
        extras.append(tag)
    return list(builtins), sorted(extras)[:PROJECT_GROUP_LIMIT]


def platform_menu_tags(project_tags: Iterable[str | None] = ()) -> tuple[list[str], list[str]]:
    """Return `(builtin_platforms, custom_workspace_platforms)`."""
    return _menu_tags(PLATFORM_TAGS, normalize_platform, project_tags)


def standard_menu_tags(project_tags: Iterable[str | None] = ()) -> tuple[list[str], list[str]]:
    """Return `(builtin_standards, custom_workspace_standards)`."""
    return _menu_tags(STANDARD_TAGS, normalize_standard, project_tags)
