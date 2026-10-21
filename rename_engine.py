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
        self.original_basename_no_ext: str = os.path.splitext(self.filename)[0]
        self.media_info: Dict[str, Any] = {}
        self.thumbnail_path: Optional[str] = None
        self.movie_name: str = ""
        self.year: str = ""
        self._source: str = ""
        self.heroines: List[str] = []
        self.scene_tag: str = ""
        self.new_filename: str = ""
        # File is not present at filepath (kept for relink); planning flags it.
        self.missing: bool = False

        # Initial parsing of filename
        year_match = re.search(r'\b(19[5-9]\d|20\d{2})\b', self.filename)
        if year_match:
            self.year = year_match.group()

        base_name = os.path.splitext(self.filename)[0]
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
) -> str:
    """Formats all elements into a sanitized, Windows-safe filename string."""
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
    ):
        self.actress_repo = actress_repo
        self.history_repo = history_repo
        self.tmdb_cache = tmdb_cache
        self.resolver = ActressResolver(
            tmdb_cache=self.tmdb_cache,
            actress_repo=self.actress_repo,
        )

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
    ) -> str:
        """Exposes canonical filename formatting, delegating to TemplateEngine if template specified."""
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
                        base, ext = os.path.splitext(dst_path)
                        counter = 1
                        while os.path.exists(final_dst_path):
                            final_dst_path = f"{base} ({counter}){ext}"
                            counter += 1
                        result.collisions += 1
                    elif strategy == "overwrite":
                        pass  # Proceed directly
                    else:
                        result.skipped += 1
                        result.operations.append(
                            _outcome(item, "skipped", reason=f"unsupported collision strategy: {strategy}")
                        )
                        continue

                # Windows MAX_PATH protection
                if len(final_dst_path) > opts.max_path_len:
                    base_dir = os.path.dirname(final_dst_path)
                    base_name = os.path.basename(final_dst_path)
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
                        )
                        for op in current_batch_ops
                        if op.get("src")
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
