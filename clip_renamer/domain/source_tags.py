"""source_tags.py — The Source tag vocabulary: canonical tokens, aliases, menu groups.

A clip's *Source tag* is the short marker that says where the release came from
(``JHS``, ``ZEE5``) or how it was produced (``WEB-DL``, ``BDREMUX``). This module owns
that vocabulary and nothing else: no Qt, no I/O, no state, no knowledge of clips.

Interface
---------
``normalize_source(value) -> str``
    The one rule for turning user input into a canonical token.

    * ``None`` or blank -> ``""``
    * a known alias (case-, space-, dot- and hyphen-insensitive) -> its canonical token
    * anything else -> ``value.strip().upper()``

    Never raises, never rejects: free text is legal, it simply is not canonicalised.
    Idempotent — normalising a canonical token returns it unchanged.

``menu_groups(project_tags=()) -> [(group label, [tags])]``
    The pick-list contents, in display order: ``Platforms``, ``Standards`` and, when
    the working set has tags the vocabulary does not know, ``In this project``.

    Data in, data out. Project tags are normalised, de-duplicated case-insensitively,
    stripped of anything already in the factory groups, sorted, and capped at
    ``PROJECT_GROUP_LIMIT`` so a long working set cannot turn the menu into a
    scrollbar. The third group is omitted when empty.

Invariants (pinned by tests/test_source_tags.py)
-------------------------------------------------
* Canonical tokens are dot-free — a dot is the template separator, so a dotted token
  would leak ``..`` into filenames — and are fixed points of :func:`normalize_source`.
* Case follows scene convention rather than a rule: ``WEB-DL`` and ``BDREMUX`` are caps,
  the familiar ``WEBRip`` / ``HDRip`` / ``BluRay`` / ``DVDScr`` spellings are kept.
* Every alias target exists in ``PLATFORM_TAGS`` or ``STANDARD_TAGS``.
* The factory groups never contain duplicates.

Enforcement lives in the domain model: ``rename_engine.VideoFile.source`` is a property
whose setter calls :func:`normalize_source`, so every assignment site (GUI commit,
plan-JSON restore, project load, CLI/MCP input) is canonical without knowing this
module exists.
"""

from __future__ import annotations

from collections.abc import Iterable

# Display order matters: Indian platforms first, global ones after.
PLATFORM_TAGS: tuple[str, ...] = (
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

# Input spellings -> canonical token. Ambiguous short aliases (bare "hs", "cam",
# "scr", "z5") are deliberately absent: nothing is rejected, so a greedy alias
# would silently rewrite a value the user meant literally.
_ALIAS_INPUTS: dict[str, tuple[str, ...]] = {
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


def _alias_key(value: str) -> str:
    """Fold a spelling to its lookup key: lower-case, without spaces, dots or hyphens."""
    return "".join(ch for ch in value.strip().lower() if ch not in " .-_")


def _build_aliases() -> dict[str, str]:
    aliases: dict[str, str] = {}
    for canonical, spellings in _ALIAS_INPUTS.items():
        aliases[_alias_key(canonical)] = canonical
        for spelling in spellings:
            aliases[_alias_key(spelling)] = canonical
    return aliases


# Built once at import: folded key -> canonical, including each token's own key.
ALIASES: dict[str, str] = _build_aliases()

PROJECT_GROUP_LIMIT = 20

__all__ = [
    "ALIASES",
    "PLATFORM_TAGS",
    "PROJECT_GROUP_LIMIT",
    "STANDARD_TAGS",
    "menu_groups",
    "normalize_source",
]


def normalize_source(value: str | None) -> str:
    """Return the canonical Source token for *value* (see module docstring)."""
    if value is None:
        return ""
    text = str(value).strip()
    if not text:
        return ""
    canonical = ALIASES.get(_alias_key(text))
    return canonical if canonical is not None else text.upper()


def menu_groups(project_tags: Iterable[str | None] = ()) -> list[tuple[str, list[str]]]:
    """Return the pick-list groups: Platforms, Standards, then In this project."""
    groups: list[tuple[str, list[str]]] = [
        ("Platforms", list(PLATFORM_TAGS)),
        ("Standards", list(STANDARD_TAGS)),
    ]

    seen = {tag.lower() for tag in PLATFORM_TAGS + STANDARD_TAGS}
    extras: list[str] = []
    for raw in project_tags or ():
        tag = normalize_source(raw)
        if not tag or tag.lower() in seen:
            continue
        seen.add(tag.lower())
        extras.append(tag)

    if extras:
        groups.append(("In this project", sorted(extras)[:PROJECT_GROUP_LIMIT]))
    return groups
