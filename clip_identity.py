"""clip_identity.py — the Clip ID identity primitive.

A **Clip ID** is the durable, opaque identity of one clip. It is minted once,
when the clip first gets a Clip Record, and never changes across renames, undo,
or re-apply. Its shape is deliberately tiny and unambiguous:

    ``cr_`` + ten Crockford Base32 characters (lowercase) = 13 characters

The Crockford alphabet omits ``i``, ``l``, ``o`` and ``u`` so a copied ID cannot
be confused with digits or other letters. The ID carries no meaning: it is not
a TMDB id, not an Actress Code, and not a hash of the file.

The filename contract places the ID as the **last dot-separated token of the
stem**, e.g. ``Movie.2024.2160p.NF.HDR10.Scene.cr_7k3m2q9xrt.mkv``. Extraction
therefore needs only one trivial rule: split the stem on the last dot and match
the anchored shape. A non-match means "no Clip ID", never an error.

This module is headless and Qt-free. It has no database, filesystem, or network
dependencies: the repository and the filename engine both build on it.
"""

from __future__ import annotations

import os
import re
import secrets
from typing import Optional

#: Prefix that makes a Clip ID recognisable at a glance.
CLIP_ID_PREFIX = "cr_"

#: Crockford Base32, lowercase. ``i``, ``l``, ``o`` and ``u`` are omitted.
CLIP_ID_ALPHABET = "0123456789abcdefghjkmnpqrstvwxyz"

#: Number of random alphabet characters after the prefix.
CLIP_ID_RANDOM_LENGTH = 10

#: Total length, including the prefix.
CLIP_ID_LENGTH = len(CLIP_ID_PREFIX) + CLIP_ID_RANDOM_LENGTH

#: Anchored canonical shape: lowercase ``cr_`` followed by ten alphabet chars.
CLIP_ID_RE = re.compile(rf"\A{CLIP_ID_PREFIX}[0-9a-hj-km-np-tv-z]{{{CLIP_ID_RANDOM_LENGTH}}}\Z")

#: Same shape, used only for extraction where input casing does not matter.
_CLIP_ID_CASELESS_RE = re.compile(CLIP_ID_RE.pattern, re.IGNORECASE)


def mint_clip_id() -> str:
    """Mint a fresh, cryptographically random Clip ID.

    Uses :mod:`secrets` (the OS CSPRNG), never :mod:`random`. The result is
    always canonical lowercase and always :data:`CLIP_ID_LENGTH` characters.
    Uniqueness is enforced by the database; a collision is retried there.
    """
    random_part = "".join(secrets.choice(CLIP_ID_ALPHABET) for _ in range(CLIP_ID_RANDOM_LENGTH))
    return f"{CLIP_ID_PREFIX}{random_part}"


def is_valid_clip_id(value: object) -> bool:
    """True when ``value`` is a canonical (lowercase) Clip ID.

    The check is anchored and total: exactly thirteen characters, the ``cr_``
    prefix, then ten characters from the Crockford alphabet. Uppercase input is
    **not** canonical; use :func:`normalize_clip_id` when casing is untrusted.
    """
    return isinstance(value, str) and CLIP_ID_RE.fullmatch(value) is not None


def normalize_clip_id(value: object) -> Optional[str]:
    """Return the canonical lowercase Clip ID for ``value``, or ``None``.

    Case-insensitive and forgiving about surrounding whitespace, which makes it
    suitable for user/CLI/MCP input. A non-match is a normal "no Clip ID"
    result, never an exception.
    """
    if not isinstance(value, str):
        return None
    candidate = value.strip().lower()
    if not _CLIP_ID_CASELESS_RE.fullmatch(candidate):
        return None
    return candidate


def extract_clip_id(value: object) -> Optional[str]:
    """Extract the Clip ID from a filename or path, or return ``None``.

    Only the **last dot-separated token of the stem** is considered, exactly as
    the filename contract promises. Input is case-insensitive and normalizes to
    lowercase; a non-match (including a token in a directory, a middle token, a
    malformed ID, ``None``, or a non-string) returns ``None`` and never raises.
    """
    try:
        text = str(value or "")
        # Accept both separators regardless of host platform, so a Windows path
        # parsed on POSIX (or vice versa) still uses only the basename.
        basename = text.replace("\\", "/").rsplit("/", 1)[-1]
        stem = os.path.splitext(basename)[0]
        return normalize_clip_id(stem.rsplit(".", 1)[-1])
    except Exception:  # extraction is a lookup, never an operation that can fail
        return None


def strip_clip_id(value: object) -> str:
    """Remove a trailing Clip ID token from a filename or path.

    ``Movie.2024.cr_7k3m2q9xrt.mkv`` becomes ``Movie.2024.mkv``. The extension
    and directory are preserved. When no Clip ID is present the input is
    returned unchanged. A bare-ID basename (``cr_xxx.mkv``) reduces to its
    extension, which keeps the helper total rather than raising.
    """
    text = str(value or "")
    if extract_clip_id(text) is None:
        return text

    slash = max(text.rfind("/"), text.rfind("\\"))
    directory, basename = (text[: slash + 1], text[slash + 1 :]) if slash >= 0 else ("", text)
    stem, extension = os.path.splitext(basename)
    parts = stem.rsplit(".", 1)
    head = parts[0] if len(parts) == 2 else ""
    return f"{directory}{head}{extension}"


def clip_id_suffix(clip_id: object) -> str:
    """Return the canonical ``.cr_xxxxxxxxxx`` filename suffix for ``clip_id``.

    Raises :class:`ValueError` for an invalid ID: this is a write-side helper,
    unlike extraction, so a bad value is a programming error rather than "no
    Clip ID".
    """
    normalized = normalize_clip_id(clip_id)
    if normalized is None:
        raise ValueError(f"Not a valid Clip ID: {clip_id!r}")
    return f".{normalized}"


def insert_clip_id(value: object, clip_id: object) -> str:
    """Return ``value`` with ``clip_id`` appended as the last stem token.

    Any existing trailing Clip ID is stripped first, so the helper is
    idempotent. The extension and directory are preserved:

        ``Movie.2024.mkv`` + ``cr_7k3m2q9xrt``
            -> ``Movie.2024.cr_7k3m2q9xrt.mkv``

    Raises :class:`ValueError` when ``clip_id`` is not a valid Clip ID.
    """
    suffix = clip_id_suffix(clip_id)
    text = strip_clip_id(value)
    stem, extension = os.path.splitext(text)
    return f"{stem}{suffix}{extension}"


def add_collision_suffix(value: object, counter: int) -> str:
    """Return ``value`` with `` (counter)`` inserted *before* its Clip ID.

    The identity must remain the last stem token, so
    ``Movie.cr_7k3m2q9xrt.mkv`` becomes ``Movie (1).cr_7k3m2q9xrt.mkv`` rather
    than ``Movie.cr_7k3m2q9xrt (1).mkv``. A filename without an ID is suffixed
    normally. Idempotence is not promised here: the counter is caller-owned.
    """
    text = str(value or "")
    clip_id = extract_clip_id(text)
    base = strip_clip_id(text) if clip_id else text
    stem, extension = os.path.splitext(base)
    suffixed = f"{stem} ({int(counter)}){extension}"
    return insert_clip_id(suffixed, clip_id) if clip_id else suffixed


__all__ = [
    "CLIP_ID_ALPHABET",
    "CLIP_ID_LENGTH",
    "CLIP_ID_PREFIX",
    "CLIP_ID_RANDOM_LENGTH",
    "CLIP_ID_RE",
    "add_collision_suffix",
    "clip_id_suffix",
    "extract_clip_id",
    "insert_clip_id",
    "is_valid_clip_id",
    "mint_clip_id",
    "normalize_clip_id",
    "strip_clip_id",
]
