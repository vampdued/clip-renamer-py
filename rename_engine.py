"""rename_engine.py — Deep module for video clip renaming.

Consolidates:
  1. VideoFile domain model and initial filename parsing.
  2. Filename formatting with Windows path safety (reserved device names and trailing spaces/dots).
  3. Heroine code matching (cache-first via TMDB, legacy codebook fallback, fuzzy matching).
  4. Collision handling (ask, skip, suffix, overwrite) and Windows MAX_PATH length truncation.
  5. Dry-run rename planning with duplicate and collision detection.
  6. Batch filesystem execution with progress callbacks, error containment, and Kodi NFO generation.
  7. Atomic rename history persistence and batch undo/rollback.
"""

from __future__ import annotations

import logging
import os
import re
import shutil
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Callable, Dict, List, Optional, Set

from actress_resolver import ActressResolver
import clip_identity
from source_tags import normalize_source

logger = logging.getLogger("rename_engine")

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

MAX_PATH_LEN = 240  # Conservative limit allowing parent directory headroom


# ---------------------------------------------------------------- VideoFile ---


class VideoFile:
    """Domain model representing a video file and its metadata."""

    def __init__(self, filepath: str):
        self.filepath: str = filepath
        self.filename: str = os.path.basename(filepath)
        self.directory: str = os.path.dirname(filepath)
        self.ext: str = os.path.splitext(filepath)[1].lower()
        # The durable Clip ID, when the filename already carries one. The
        # plan resolves this from the filename, then the Clip Record, then a
        # fresh mint; a clip parsed from an identified filename keeps its ID.
        self.clip_id: Optional[str] = clip_identity.extract_clip_id(self.filename)
        #: The Clip Record revision this working-set row was read from or last
        #: wrote. 0 means "unknown" - an old project, a legacy row, or an
        #: unrecorded clip. The reconciler uses it to distinguish stale from
        #: conflict; it is never inferred from a timestamp.
        self.record_revision: int = 0
        # "From Filename" provenance and the initial movie/year parse must not
        # treat the identity token as part of the human-readable name.
        parse_filename = clip_identity.strip_clip_id(self.filename)
        self.original_basename_no_ext: str = os.path.splitext(parse_filename)[0]
        self.media_info: Dict[str, Any] = {}
        self.thumbnail_path: Optional[str] = None
        self.movie_name: str = ""
        self.year: str = ""
        self.tmdb_movie_id: Optional[int] = None
        self.media_type: str = ""
        self.content_type: str = ""
        self._source: str = ""
        self.heroines: List[str] = []
        self.scene_tag: str = ""
        self.new_filename: str = ""
        # File is not present at filepath (kept for relink); planning flags it.
        self.missing: bool = False

        # Initial parsing of filename (the ID token is already stripped).
        year_match = re.search(r'\b(19[5-9]\d|20\d{2})\b', parse_filename)
        if year_match:
            self.year = year_match.group()

        base_name = os.path.splitext(parse_filename)[0]
        name_no_year = re.sub(r'\b(19[5-9]\d|20\d{2})\b', '', base_name).strip()
        self.movie_name = ' '.join(re.sub(r'[._-]+', ' ', name_no_year).split()).strip()

    @property
    def source(self) -> str:
        """The clip's Source tag, always canonical (see source_tags)."""
        return self._source

    @source.setter
    def source(self, value: Any) -> None:
        """Canonicalise on assignment so no caller has to remember the rule.

        Covers GUI commits, plan-JSON restore, project load and CLI/MCP input;
        ``None`` and non-strings coerce to canonical text instead of raising.
        """
        self._source = normalize_source(value)

    def __repr__(self) -> str:
        return f"<VideoFile: {self.filename}>"

    def retarget(self, new_path: str) -> None:
        """Points this clip at a new filesystem location (batch undo / re-apply).

        Only the path-derived attributes change — movie, cast, scene tag, and
        media info are metadata and follow the clip. ``original_basename_no_ext``
        deliberately keeps the import-time basename: it is the "From Filename"
        source for scene tags, not a byproduct of the current path.
        """
        self.filepath = new_path
        self.filename = os.path.basename(new_path)
        self.directory = os.path.dirname(new_path)
        self.ext = os.path.splitext(new_path)[1].lower()
        self.missing = not os.path.exists(new_path)


# ---------------------------------------------------------------- Options & Results ---


@dataclass
class RenameOptions:
    """Configuration options for planning and execution."""

    collision_strategy: str = "ask"  # "ask", "skip", "suffix", "overwrite"
    generate_nfo: bool = False
    include_media_format: bool = True
    max_path_len: int = MAX_PATH_LEN
    template_pattern: Optional[str] = None
    #: Overwriting a destination that belongs to a *different* Clip ID merges
    #: two distinct clips. It is refused unless this is explicitly set (CLI/MCP
    #: ``force``, GUI's confirmed overwrite of an identified file).
    force_overwrite_different_clip: bool = False


@dataclass
class RenamePlanItem:
    """Individual item in a rename plan.

    Identified by paths, never by table row: presentation coordinates do not
    belong in the headless plan. The presentation layer maps src/dst back to
    rows when mirroring results into the table.
    """

    video: VideoFile
    original_name: str
    proposed_name: str
    src_path: str
    dst_path: str
    status: str  # "unchanged", "will-rename", "exists", "missing", "will-rename, duplicate-name", etc.


@dataclass
class RenamePlan:
    """Dry-run rename plan across candidate files."""

    items: List[RenamePlanItem] = field(default_factory=list)

    @property
    def total_count(self) -> int:
        return len(self.items)

    @property
    def pending_items(self) -> List[RenamePlanItem]:
        """Items asking for a filesystem change — everything that is not already correct.

        This is the set :meth:`RenameEngine.execute_plan` will act on, so the dry
        run and the execution always agree on what counts as "to rename".
        """
        return [item for item in self.items if item.status not in ("unchanged", "missing")]

    @property
    def will_rename_items(self) -> List[RenamePlanItem]:
        return [item for item in self.items if "will-rename" in item.status]

    @property
    def unchanged_count(self) -> int:
        return sum(1 for item in self.items if item.status == "unchanged")

    @property
    def exists_count(self) -> int:
        return sum(1 for item in self.items if "exists" in item.status)

    @property
    def missing_count(self) -> int:
        return sum(1 for item in self.items if "missing" in item.status)

    @property
    def duplicate_count(self) -> int:
        return sum(1 for item in self.items if "duplicate-name" in item.status)


@dataclass
class RenameBatchResult:
    """Results from batch execution."""

    total_considered: int = 0
    renamed: int = 0
    skipped: int = 0
    collisions: int = 0
    safety_adjustments: int = 0
    path_too_long_skips: int = 0
    errors_count: int = 0
    errors: List[str] = field(default_factory=list)
    # Per-item outcomes for every considered item: renamed, error, skipped
    # (with a reason), or cancelled. History recording uses its own list, so
    # skipped entries never become undoable batch items.
    operations: List[Dict[str, Any]] = field(default_factory=list)
    cancelled: bool = False
    # Stable id of the recorded history batch, when one was written.
    # Lets callers address the batch for undo without re-querying.
    batch_id: Optional[int] = None


@dataclass
class UndoResult:
    """Result from an undo operation."""

    success_count: int = 0
    issues: List[str] = field(default_factory=list)


# ---------------------------------------------------------------- Logic Helpers ---


def match_heroines(input_names: List[str], actress_repo: Any = None, tmdb_cache: Any = None) -> List[str]:
    """Matches a list of names to heroine codes, with fuzzy matching.

    Resolution order per name:
      1. tmdb_cache (cache-first so identified actresses resolve offline)
      2. Actress repository: exact -> alias -> fuzzy (difflib 0.75 cutoff)
      3. No match -> omitted here; format_filename falls back to HN0

    Delegates to :class:`actress_resolver.ActressResolver`, the single
    rulebook shared with the Clip Record projection.
    """
    return ActressResolver(tmdb_cache=tmdb_cache, actress_repo=actress_repo).codes_for(input_names)


def sanitize_token(
    text: Any,
    default_val: str = "UNK",
    is_movie_title: bool = False,
    allow_space: bool = False,
    max_len: Optional[int] = None,
) -> str:
    """Sanitizes an individual filename token."""
    text_str = str(text) if text is not None else ""
    if not text_str.strip():
        return default_val if not (is_movie_title and not text_str) else ""

    text_str = re.sub(r'[<>:"/\\|?*]', '', text_str)
    text_str = text_str.replace('&', 'and')

    if is_movie_title:
        text_str = re.sub(r'\s+', '.', text_str.strip())
    elif allow_space:
        text_str = text_str.strip()
    else:
        text_str = re.sub(r'\s+', '', text_str.strip())

    if max_len and len(text_str) > max_len:
        text_str = text_str[:max_len]

    return text_str if text_str else default_val


def format_filename(
    movie: str,
    year: Any,
    resolution: str,
    source: str,
    heroine_codes: List[str],
    scene_tag: str,
    ext: str,
    media_format: str = "",
    include_media_format: bool = True,
    clip_id: str = "",
) -> str:
    """Formats all elements into a sanitized, Windows-safe filename string.

    ``clip_id`` is appended as the last stem token when supplied. The modern
    path is the template engine (which enforces this unconditionally); this
    legacy formatter stays for direct callers and tests.
    """
    movie_clean = sanitize_token(movie, "MovieName", is_movie_title=True)
    year_clean = sanitize_token(year if year else "XXXX", "Year", max_len=4)
    res_clean = sanitize_token(resolution if resolution and resolution.strip() else "Res", "Res", max_len=10)
    source_clean = sanitize_token(source.upper() if source and source.strip() else "SRC", "SRC", max_len=10)

    heroine_part = "".join(sorted(list(set(h.strip().upper() for h in heroine_codes if h.strip()))))
    if not heroine_part:
        heroine_part = "HN0"

    scene_clean = sanitize_token(scene_tag, "", allow_space=True)
    scene_part = ""
    if scene_clean:
        scene_part = "." + re.sub(r'[\s.]+', '.', scene_clean).strip('.')

    media_format_part = ""
    if include_media_format and media_format and media_format.upper() not in ["UNK", "SDR", ""]:
        media_format_part = "." + sanitize_token(media_format.upper(), max_len=10)

    ext_lower = (ext if ext.startswith('.') else '.' + ext).lower()

    parts = [
        part for part in [movie_clean, year_clean, res_clean, source_clean + media_format_part, heroine_part] if part
    ]
    filename_base = ".".join(parts)

    filename_final = filename_base + scene_part + ext_lower
    filename_final = re.sub(r'\.+', '.', filename_final).strip('.')
    if not filename_final.endswith(ext_lower):
        base, _ = os.path.splitext(filename_final)
        filename_final = base + ext_lower

    # Reserved device name protection (Windows)
    base_no_ext, ext_part = os.path.splitext(filename_final)
    if base_no_ext.upper() in WINDOWS_RESERVED_NAMES:
        filename_final = base_no_ext + "_FILE" + ext_part

    # Avoid trailing dot or space (Windows invalid)
    filename_final = filename_final.rstrip(' .')
    if not filename_final or filename_final == ext_lower:
        filename_final = "RENAMED" + ext_lower

    if clip_id:
        filename_final = clip_identity.insert_clip_id(filename_final, clip_id)

    return filename_final


# ---------------------------------------------------------------- NFO & History ---


def save_nfo(video_data: Dict[str, Any], output_path: str) -> None:
    """Generates an NFO file in Kodi-compatible XML format alongside output_path."""
    movie = ET.Element("movie")

    title = ET.SubElement(movie, "title")
    title.text = video_data.get("title", "Untitled Clip")

    year = ET.SubElement(movie, "year")
    year.text = str(video_data.get("year", "2025"))

    plot = ET.SubElement(movie, "plot")
    plot.text = video_data.get("plot", "")

    for tag_text in video_data.get("tags", []):
        tag = ET.SubElement(movie, "tag")
        tag.text = str(tag_text)

    for actress in video_data.get("actresses", []):
        actor = ET.SubElement(movie, "actor")
        name = ET.SubElement(actor, "name")
        name.text = str(actress)

    tree = ET.ElementTree(movie)
    nfo_filename = os.path.splitext(output_path)[0] + ".nfo"
    tree.write(nfo_filename, encoding="utf-8", xml_declaration=True)


# ---------------------------------------------------------------- RenameEngine ---


class RenameEngine:
    """Deep module coordinating planning, collision resolution, batch moves, and undo."""

    def __init__(
        self,
        tmdb_cache: Any = None,
        actress_repo: Any = None,
        history_repo: Any = None,
        clip_repo: Any = None,
    ):
        self.actress_repo = actress_repo
        self.history_repo = history_repo
        self.clip_repo = clip_repo
        self.tmdb_cache = tmdb_cache
        self.resolver = ActressResolver(
            tmdb_cache=self.tmdb_cache,
            actress_repo=self.actress_repo,
        )

    def resolve_clip_id(self, video: VideoFile) -> str:
        """Resolve the identity a plan item will carry, in the contract order.

        Existing filename token, then the durable Clip Record at the current
        path, then a fresh mint. The resolved ID is stored on the clip so the
        preview, the plan JSON, and execution all name the same identity. This
        is a read-only resolution: writing the Clip Record happens on execute
        (headless) or when the GUI adds the clip (which mints eagerly).
        """
        existing = clip_identity.normalize_clip_id(getattr(video, "clip_id", None))
        if existing is None:
            existing = clip_identity.extract_clip_id(getattr(video, "filename", "") or "")
        if existing is None:
            existing = clip_identity.extract_clip_id(getattr(video, "filepath", "") or "")
        if existing is None and self.clip_repo is not None:
            try:
                record = self.clip_repo.get_by_path(video.filepath)
            except Exception:
                record = None
            if record is not None:
                existing = clip_identity.normalize_clip_id(record.clip_id)
        if existing is None:
            existing = clip_identity.mint_clip_id()
        video.clip_id = existing
        return existing

    def format_filename(
        self,
        movie: str,
        year: Any,
        resolution: str,
        source: str,
        heroine_codes: List[str],
        scene_tag: str,
        ext: str,
        media_format: str = "",
        include_media_format: bool = True,
        template_pattern: Optional[str] = None,
        clip_id: str = "",
    ) -> str:
        """Exposes canonical filename formatting, delegating to TemplateEngine if template specified."""
        effective_clip_id = clip_identity.normalize_clip_id(clip_id) or clip_identity.mint_clip_id()
        if template_pattern:
            from template_engine import TemplateEngine

            return TemplateEngine.render(
                pattern=template_pattern,
                movie=movie,
                year=year,
                resolution=resolution,
                source=source,
                heroine_codes=heroine_codes,
                scene_tag=scene_tag,
                ext=ext,
                media_format=media_format if include_media_format else "",
                clip_id=effective_clip_id,
            )
        return format_filename(
            movie=movie,
            year=year,
            resolution=resolution,
            source=source,
            heroine_codes=heroine_codes,
            scene_tag=scene_tag,
            ext=ext,
            media_format=media_format,
            include_media_format=include_media_format,
            clip_id=effective_clip_id,
        )

    def match_heroines(self, input_names: List[str]) -> List[str]:
        """Matches heroine names using configured codebook and TMDB cache."""
        return self.resolver.codes_for(input_names)

    def plan_batch(self, files: List[VideoFile], options: Optional[RenameOptions] = None) -> RenamePlan:
        """Constructs a dry-run rename plan across candidate files."""
        opts = options or RenameOptions()
        seen_new_names: Set[str] = set()
        plan_items: List[RenamePlanItem] = []

        for video in files:
            heroine_codes = self.match_heroines(video.heroines)
            clip_id = self.resolve_clip_id(video)
            proposed = self.format_filename(
                movie=video.movie_name,
                year=video.year,
                resolution=video.media_info.get('resolution', ''),
                source=video.source,
                heroine_codes=heroine_codes,
                scene_tag=video.scene_tag,
                ext=video.ext,
                media_format=video.media_info.get('media_format', ''),
                include_media_format=opts.include_media_format,
                template_pattern=opts.template_pattern,
                clip_id=clip_id,
            )

            current_path = video.filepath
            dst_path = os.path.join(video.directory, proposed)
            is_unchanged = os.path.normpath(current_path) == os.path.normpath(dst_path)

            if not os.path.exists(current_path):
                # Source is gone: never pending, so a plan built from a working set
                # that keeps missing clips stays executable for every present clip.
                status = "missing"
            elif is_unchanged:
                status = "unchanged"
            else:
                status = "exists" if os.path.exists(dst_path) else "will-rename"
                if proposed in seen_new_names:
                    status += ", duplicate-name"

            seen_new_names.add(proposed)
            plan_items.append(
                RenamePlanItem(
                    video=video,
                    original_name=os.path.basename(current_path),
                    proposed_name=proposed,
                    src_path=current_path,
                    dst_path=dst_path,
                    status=status,
                )
            )

        return RenamePlan(items=plan_items)

    def _destination_clip_id(self, path: str) -> Optional[str]:
        """The identity already occupying ``path``, from the DB then the name.

        A destination with no identity (a legacy file) is not a conflict: there
        is nothing to merge. Two different IDs are.
        """
        if self.clip_repo is not None:
            # Identity arbitration needs the database: a lookup failure must
            # surface rather than degrade to parsing the filename.
            record = self.clip_repo.get_by_path(path)
            if record is not None and record.clip_id:
                return clip_identity.normalize_clip_id(record.clip_id)
        return clip_identity.extract_clip_id(path)

    def _project_renamed_clip(
        self,
        item: RenamePlanItem,
        src_path: str,
        final_dst_path: str,
        *,
        replace_destination: bool = False,
    ) -> Optional[str]:
        """Rekey (or create) the Clip Record after a successful move.

        The record found at the source path is moved in place, preserving the
        Clip ID, cast, TMDB identity, original path, and revision history. When
        no record exists — a rename that started outside the GUI — a minimal
        record is created with the plan's ID, closing the headless gap. A
        projection failure is logged and never fails the rename itself.

        Returns the identity written, or ``None`` when no repository is wired.

        ``replace_destination`` is set only when the user explicitly forced an
        overwrite across identities. The overwritten clip no longer exists, so
        its stale record is removed before the source identity takes the path.
        """
        if self.clip_repo is None:
            return None
        video = item.video
        if replace_destination:
            try:
                self.clip_repo.delete(final_dst_path)
            except Exception as exc:
                logger.warning("Could not remove overwritten Clip Record at %s: %s", final_dst_path, exc)
        clip_id = clip_identity.normalize_clip_id(getattr(video, "clip_id", None))
        if clip_id is None:
            clip_id = clip_identity.extract_clip_id(final_dst_path)
        now = datetime.now().strftime("%Y-%m-%dT%H:%M:%S")
        size_bytes: Optional[int] = None
        mtime: Optional[int] = None
        try:
            stat = os.stat(final_dst_path)
            size_bytes = stat.st_size
            mtime = int(stat.st_mtime)
        except OSError:
            pass
        try:
            moved = self.clip_repo.rekey(
                src_path,
                final_dst_path,
                filename=os.path.basename(final_dst_path),
                size_bytes=size_bytes,
                mtime=mtime,
                renamed_at=now,
                clip_id=clip_id,
            )
            if moved is not None:
                video.clip_id = moved.clip_id
                return moved.clip_id
            # No record existed: execution itself creates one (headless
            # renames must be first-class, not a path with no identity).
            from database.clip_repo import ClipRecordModel

            media = getattr(video, "media_info", None) or {}
            record = ClipRecordModel(
                path=final_dst_path,
                clip_id=clip_id,
                original_path=src_path,
                filename=os.path.basename(final_dst_path),
                movie_title=str(getattr(video, "movie_name", "") or ""),
                year=str(getattr(video, "year", "") or ""),
                resolution=str(media.get("resolution") or ""),
                media_format=str(media.get("media_format") or ""),
                duration=str(media.get("duration") or ""),
                source=str(getattr(video, "source", "") or ""),
                scene_tag=str(getattr(video, "scene_tag", "") or ""),
                size_bytes=size_bytes,
                mtime=mtime,
                renamed_at=now,
                last_seen_at=now,
                updated_at=now,
            )
            written = self.clip_repo.upsert(record)
            video.clip_id = written.clip_id
            return written.clip_id
        except Exception as exc:
            logger.warning("Could not project Clip Record %s -> %s: %s", src_path, final_dst_path, exc)
            return None

    def execute_plan(
        self,
        plan: RenamePlan,
        options: Optional[RenameOptions] = None,
        on_collision: Optional[Callable[[str, str], str]] = None,
        on_progress: Optional[Callable[[int, int, str], None]] = None,
    ) -> RenameBatchResult:
        """Executes the operations specified in plan with collision handling and undo recording.

        This is the single execution entry point: a plan is the only way in, so callers
        (direct rename, confirmed dry run) cannot drift from what was previewed.

        on_collision: optional callback taking (src_path, dst_path) -> 'overwrite'|'skip'|'suffix'|'cancel'.
        on_progress: optional callback taking (current_idx, total_count, filename).
        """
        opts = options or RenameOptions()
        items_to_rename = plan.pending_items

        result = RenameBatchResult(total_considered=len(items_to_rename))
        if not items_to_rename:
            return result

        current_batch_ops: List[Dict[str, Any]] = []

        def _outcome(item: RenamePlanItem, status: str, *, reason: str = "") -> Dict[str, Any]:
            """Report one item's fate without touching the history batch."""
            record: Dict[str, Any] = {
                "src": item.src_path,
                "dst": item.dst_path,
                "original_name": item.original_name,
                "new_name": os.path.basename(item.dst_path),
                "clip_id": clip_identity.normalize_clip_id(getattr(item.video, "clip_id", None)),
                "status": status,
            }
            if reason:
                record["reason"] = reason
            return record

        for idx, item in enumerate(items_to_rename):
            if on_progress:
                on_progress(idx + 1, len(items_to_rename), item.original_name)

            src_path = item.src_path
            dst_path = item.dst_path
            video = item.video
            final_dst_path = dst_path
            replace_destination = False

            try:
                # Collision handling
                if os.path.exists(dst_path):
                    strategy = opts.collision_strategy
                    if strategy == "ask" and on_collision:
                        chosen = on_collision(src_path, dst_path)
                        if chosen == "cancel":
                            result.cancelled = True
                            for pending in items_to_rename[idx:]:
                                result.operations.append(_outcome(pending, "cancelled", reason="batch cancelled"))
                            break
                        strategy = chosen

                    if strategy == "skip":
                        result.skipped += 1
                        result.operations.append(_outcome(item, "skipped", reason="destination exists"))
                        continue
                    elif strategy == "suffix":
                        counter = 1
                        while os.path.exists(final_dst_path):
                            final_dst_path = os.path.join(
                                os.path.dirname(dst_path),
                                clip_identity.add_collision_suffix(os.path.basename(dst_path), counter),
                            )
                            counter += 1
                        result.collisions += 1
                    elif strategy == "overwrite":
                        destination_id = self._destination_clip_id(dst_path)
                        source_id = clip_identity.normalize_clip_id(getattr(video, "clip_id", None))
                        if destination_id and source_id and destination_id != source_id:
                            if not opts.force_overwrite_different_clip:
                                result.skipped += 1
                                result.operations.append(
                                    _outcome(
                                        item,
                                        "skipped",
                                        reason=(
                                            f"destination belongs to clip {destination_id!r}, not {source_id!r}; "
                                            "refusing to merge two clips without force"
                                        ),
                                    )
                                )
                                continue
                            # Explicitly forced: the other clip is being
                            # replaced, so its record must not survive at the
                            # path with stale metadata.
                            replace_destination = True
                    else:
                        result.skipped += 1
                        result.operations.append(
                            _outcome(item, "skipped", reason=f"unsupported collision strategy: {strategy}")
                        )
                        continue

                # The source's durable owner wins over a filename token. A plan
                # whose ID disagrees with the record at the source path would
                # otherwise move the file and orphan/replace the wrong row.
                if self.clip_repo is not None:
                    source_id = clip_identity.normalize_clip_id(getattr(video, "clip_id", None))
                    owner = self._destination_clip_id(src_path)
                    if owner and source_id and owner != source_id:
                        result.skipped += 1
                        result.operations.append(
                            _outcome(
                                item,
                                "skipped",
                                reason=(
                                    f"source path belongs to clip {owner!r}, not {source_id!r}; "
                                    "re-plan to use the record's identity"
                                ),
                            )
                        )
                        continue

                # Windows MAX_PATH protection. The Clip ID and the extension are
                # reserved first; only the human-readable stem is shortened, and
                # the result still ends with the same identity.
                if len(final_dst_path) > opts.max_path_len:
                    base_dir = os.path.dirname(final_dst_path)
                    base_name = os.path.basename(final_dst_path)
                    extn = os.path.splitext(base_name)[1]
                    identity = clip_identity.extract_clip_id(base_name)
                    if identity:
                        identity_suffix = f".{identity}"
                        human = clip_identity.strip_clip_id(base_name)
                        human_stem = os.path.splitext(human)[0]
                        allowed_len = opts.max_path_len - len(base_dir) - len(extn) - len(identity_suffix) - 1
                        truncated = human_stem[: max(0, allowed_len)].rstrip(" .")
                        candidate = os.path.join(base_dir, f"{truncated}{identity_suffix}{extn}")
                        if allowed_len < 1 or not truncated or len(candidate) > opts.max_path_len:
                            result.path_too_long_skips += 1
                            result.skipped += 1
                            result.operations.append(
                                _outcome(
                                    item,
                                    "skipped",
                                    reason=(
                                        f"destination path exceeds {opts.max_path_len} chars and the "
                                        "Clip ID and extension cannot fit"
                                    ),
                                )
                            )
                            continue
                        final_dst_path = candidate
                    else:
                        name_no_ext, extn = os.path.splitext(base_name)
                        allowed_len = opts.max_path_len - len(base_dir) - len(extn) - 1
                        if allowed_len < 10:
                            result.path_too_long_skips += 1
                            raise OSError(
                                f"Destination path exceeds {opts.max_path_len} chars and cannot be safely truncated."
                            )
                        truncated = name_no_ext[:allowed_len]
                        final_dst_path = os.path.join(base_dir, truncated + extn)
                    result.safety_adjustments += 1

                # Ensure destination directory exists (for subfolder naming templates)
                dst_dir = os.path.dirname(final_dst_path)
                if dst_dir and not os.path.exists(dst_dir):
                    os.makedirs(dst_dir, exist_ok=True)

                # Perform filesystem move
                shutil.move(src_path, final_dst_path)
                logger.info(f"Renamed: {os.path.basename(src_path)} -> {os.path.basename(final_dst_path)}")

                # Only path-derived fields change. original_basename_no_ext is
                # import provenance for the "From Filename" scene source and
                # deliberately survives renames (see VideoFile.retarget).
                video.retarget(final_dst_path)

                # Identity follows the file: rekey the existing Clip Record (or
                # create the minimal one a headless rename never had). The ID is
                # immutable, so this updates one row instead of inserting another.
                clip_id = self._project_renamed_clip(
                    item,
                    src_path,
                    final_dst_path,
                    replace_destination=replace_destination,
                )
                if clip_id is None:
                    # Reporting identity must not depend on a repository being
                    # wired: the plan already resolved it.
                    clip_id = clip_identity.normalize_clip_id(getattr(video, "clip_id", None)) or (
                        clip_identity.extract_clip_id(final_dst_path)
                    )

                # Optional Kodi NFO generation
                nfo_path: Optional[str] = None
                if opts.generate_nfo:
                    try:
                        nfo_data = {
                            "title": f"{video.movie_name} - {video.scene_tag}" if video.scene_tag else video.movie_name,
                            "year": video.year,
                            "plot": f"{video.scene_tag} scene featuring {', '.join(video.heroines)}"
                            if video.heroines
                            else video.scene_tag,
                            "tags": [
                                t for t in [video.scene_tag, video.source, video.media_info.get('resolution', '')] if t
                            ],
                            "actresses": video.heroines,
                        }
                        save_nfo(nfo_data, final_dst_path)
                        # Record the written path so undo/re-apply can move the
                        # exact NFO back and forth instead of guessing it later.
                        candidate_nfo = os.path.splitext(final_dst_path)[0] + ".nfo"
                        if os.path.exists(candidate_nfo):
                            nfo_path = candidate_nfo
                    except Exception as nfo_e:
                        logger.warning(f"Could not generate .nfo for {video.filename}: {nfo_e}")

                result.renamed += 1
                op_record = {
                    'src': src_path,
                    'dst': final_dst_path,
                    'original_name': os.path.basename(src_path),
                    'new_name': os.path.basename(final_dst_path),
                    'clip_id': clip_id,
                    'status': 'renamed',
                    'nfo_path': nfo_path,
                }
                current_batch_ops.append(op_record)
                result.operations.append(op_record)

            except Exception as e:
                err_msg = str(e)
                logger.error(f"Rename failed for {src_path} -> {final_dst_path}: {err_msg}")
                result.errors_count += 1
                result.errors.append(f"{os.path.basename(src_path)}: {err_msg}")
                op_record = {
                    'src': src_path,
                    'dst': '',
                    'original_name': os.path.basename(src_path),
                    'new_name': '',
                    'clip_id': clip_identity.normalize_clip_id(getattr(video, "clip_id", None)),
                    'status': 'error',
                    'error': err_msg,
                }
                current_batch_ops.append(op_record)
                result.operations.append(op_record)

        # Record history if files were successfully renamed.
        # HistoryRepository is the single history store: no JSON writes here.
        if result.renamed > 0:
            if self.history_repo:
                try:
                    from database.history_repo import RenameBatchModel, RenameItemModel

                    items = [
                        RenameItemModel(
                            src_path=op.get("src", ""),
                            dst_path=op.get("dst", ""),
                            status=op.get("status", "success"),
                            nfo_path=op.get("nfo_path"),
                            clip_id=op.get("clip_id"),
                        )
                        for op in current_batch_ops
                        # History is the undo store: only applied renames become
                        # items. Failures stay in the per-item result envelope.
                        if op.get("src") and op.get("status") in ("renamed", "success")
                    ]
                    batch_model = RenameBatchModel(
                        timestamp=datetime.now().isoformat(),
                        total_files=len(items),
                        strategy_used=opts.collision_strategy,
                        items=items,
                    )
                    self.history_repo.record_batch(batch_model)
                    # Surface the recorded id so callers can address this exact
                    # batch (e.g. for undo) even if another writer interleaves.
                    result.batch_id = batch_model.id
                except Exception as e:
                    logger.warning("Could not record batch to history_repo: %s", e)

        return result

    def undo_batch(self, batch_id: int) -> UndoResult:
        """Rolls back a batch rename by stable batch id, restoring original filenames and NFOs.

        History lives in a single store (HistoryRepository): there is no JSON
        index to go stale, so an id can never address the wrong batch.
        """
        if self.history_repo is None:
            return UndoResult(0, ["No rename history store available."])
        success_count, issues = self.history_repo.undo_batch(batch_id)
        return UndoResult(success_count=success_count, issues=issues)

    def reapply_batch(self, batch_id: int) -> UndoResult:
        """Re-applies a previously undone batch: restores the renamed filenames and NFOs.

        The redo counterpart of :meth:`undo_batch`. Item-level undo state means
        a partially undone batch re-applies exactly the items that were rolled
        back, and a partial failure leaves the rest addressable.
        """
        if self.history_repo is None:
            return UndoResult(0, ["No rename history store available."])
        success_count, issues = self.history_repo.reapply_batch(batch_id)
        return UndoResult(success_count=success_count, issues=issues)
