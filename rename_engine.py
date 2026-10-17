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

import json
import logging
import os
import re
import shutil
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from datetime import datetime
from difflib import get_close_matches
from typing import Any, Callable, Dict, List, Optional, Set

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
        self.source: str = ""
        self.heroines: List[str] = []
        self.scene_tag: str = ""
        self.new_filename: str = ""

        # Initial parsing of filename
        year_match = re.search(r'\b(19[5-9]\d|20\d{2})\b', self.filename)
        if year_match:
            self.year = year_match.group()

        base_name = os.path.splitext(self.filename)[0]
        name_no_year = re.sub(r'\b(19[5-9]\d|20\d{2})\b', '', base_name).strip()
        self.movie_name = ' '.join(re.sub(r'[._-]+', ' ', name_no_year).split()).strip()

    def __repr__(self) -> str:
        return f"<VideoFile: {self.filename}>"


# ---------------------------------------------------------------- Options & Results ---


@dataclass
class RenameOptions:
    """Configuration options for planning and execution."""

    collision_strategy: str = "ask"  # "ask", "skip", "suffix", "overwrite"
    generate_nfo: bool = False
    include_media_format: bool = True
    history_file: str = "rename_history.json"
    max_path_len: int = MAX_PATH_LEN
    template_pattern: Optional[str] = None


@dataclass
class RenamePlanItem:
    """Individual item in a rename plan."""

    video: VideoFile
    row: int
    original_name: str
    proposed_name: str
    src_path: str
    dst_path: str
    status: str  # "unchanged", "will-rename", "exists", "will-rename, duplicate-name", etc.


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
        return [item for item in self.items if item.status != "unchanged"]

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
    operations: List[Dict[str, Any]] = field(default_factory=list)
    cancelled: bool = False


@dataclass
class UndoResult:
    """Result from an undo operation."""

    success_count: int = 0
    issues: List[str] = field(default_factory=list)


# ---------------------------------------------------------------- Logic Helpers ---


def match_heroines(
    input_names: List[str], heroine_data: Dict[str, Dict[str, Any]], tmdb_cache: Any = None
) -> List[str]:
    """Matches a list of names to heroine codes, with fuzzy matching.

    Resolution order per name:
      1. tmdb_cache (cache-first so identified actresses resolve offline)
      2. Legacy heroine_data: exact -> alias -> fuzzy (difflib 0.75 cutoff)
      3. No match -> omitted here; format_filename falls back to HN0
    """
    matched_codes: List[str] = []
    if not heroine_data and tmdb_cache is None:
        return [name[:3].upper().replace(" ", "") for name in input_names if name.strip()][:3]

    for name in input_names:
        name_lower = name.lower().strip()
        if not name_lower:
            continue

        found_code: Optional[str] = None
        # (1) TMDB cache first
        if tmdb_cache is not None:
            try:
                hit = tmdb_cache.find_by_name(name)
            except Exception:
                hit = None
            if hit and hit.get("tmdb_id"):
                found_code = "TMDB%d" % int(hit["tmdb_id"])

        # (2) Legacy codebook: exact -> alias
        if not found_code and heroine_data:
            if name in heroine_data and 'code' in heroine_data[name]:
                found_code = heroine_data[name]['code']
            else:
                for full_n, data in heroine_data.items():
                    if name_lower == full_n.lower() or name_lower in [a.lower() for a in data.get('aliases', [])]:
                        found_code = data['code']
                        break

        # (3) Fuzzy match
        if not found_code and heroine_data:
            all_names_aliases_for_fuzzy = []
            name_to_code_map_fuzzy = {}
            for f_name, h_data in heroine_data.items():
                f_name_l = f_name.lower()
                all_names_aliases_for_fuzzy.append(f_name_l)
                name_to_code_map_fuzzy[f_name_l] = h_data['code']
                for alias in h_data.get('aliases', []):
                    alias_l = alias.lower()
                    if alias_l not in name_to_code_map_fuzzy:
                        all_names_aliases_for_fuzzy.append(alias_l)
                        name_to_code_map_fuzzy[alias_l] = h_data['code']

            close_matches = get_close_matches(name_lower, list(set(all_names_aliases_for_fuzzy)), n=1, cutoff=0.75)
            if close_matches:
                found_code = name_to_code_map_fuzzy.get(close_matches[0])

        if found_code and found_code not in matched_codes:
            matched_codes.append(found_code)

    return sorted(list(set(matched_codes)))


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


def load_history(history_file: str) -> List[Dict[str, Any]]:
    """Loads rename history from a JSON file."""
    if os.path.exists(history_file):
        try:
            with open(history_file, 'r', encoding='utf-8') as f:
                return json.load(f)
        except (json.JSONDecodeError, IOError) as e:
            logger.warning(f"Could not load history file {history_file}: {e}")
    return []


def save_history(history_data: List[Dict[str, Any]], history_file: str) -> None:
    """Atomically saves rename history to a JSON file."""
    try:
        temp_file = history_file + f".tmp.{os.getpid()}"
        with open(temp_file, 'w', encoding='utf-8') as f:
            json.dump(history_data, f, indent=2, ensure_ascii=False)
        os.replace(temp_file, history_file)
    except IOError as e:
        logger.error(f"Could not save history file {history_file}: {e}")


def load_heroine_codes(filename: str) -> Dict[str, Dict[str, Any]]:
    """Loads heroine codes from a JSON file."""
    try:
        with open(filename, 'r', encoding='utf-8') as f:
            data = json.load(f)
        return {k: v for k, v in data.items() if isinstance(v, dict) and 'code' in v}
    except (FileNotFoundError, json.JSONDecodeError, IOError) as e:
        logger.warning(f"Could not load heroine codes file {filename}: {e}")
        return {}


# ---------------------------------------------------------------- RenameEngine ---


class RenameEngine:
    """Deep module coordinating planning, collision resolution, batch moves, and undo."""

    def __init__(
        self,
        heroine_data: Optional[Dict[str, Dict[str, Any]]] = None,
        tmdb_cache: Any = None,
        actress_repo: Any = None,
        history_repo: Any = None,
    ):
        self.actress_repo = actress_repo
        self.history_repo = history_repo
        if heroine_data is not None:
            self.heroine_data = heroine_data
        elif self.actress_repo is not None:
            self.heroine_data = self.actress_repo.as_codebook_dict()
        else:
            self.heroine_data = {}
        self.tmdb_cache = tmdb_cache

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
        return match_heroines(input_names, self.heroine_data, self.tmdb_cache)

    def plan_batch(self, files: List[VideoFile], options: Optional[RenameOptions] = None) -> RenamePlan:
        """Constructs a dry-run rename plan across candidate files."""
        opts = options or RenameOptions()
        seen_new_names: Set[str] = set()
        plan_items: List[RenamePlanItem] = []

        for default_idx, video in enumerate(files):
            row_idx = getattr(video, '_table_row', default_idx)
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

            if is_unchanged:
                status = "unchanged"
            else:
                status = "exists" if os.path.exists(dst_path) else "will-rename"
                if proposed in seen_new_names:
                    status += ", duplicate-name"

            seen_new_names.add(proposed)
            plan_items.append(
                RenamePlanItem(
                    video=video,
                    row=row_idx,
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
                            break
                        strategy = chosen

                    if strategy == "skip":
                        result.skipped += 1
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

                # Update video domain model
                video.filepath = final_dst_path
                video.filename = os.path.basename(final_dst_path)
                video.original_basename_no_ext = os.path.splitext(video.filename)[0]

                # Optional Kodi NFO generation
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
                    except Exception as nfo_e:
                        logger.warning(f"Could not generate .nfo for {video.filename}: {nfo_e}")

                result.renamed += 1
                op_record = {
                    'src': src_path,
                    'dst': final_dst_path,
                    'original_name': os.path.basename(src_path),
                    'new_name': os.path.basename(final_dst_path),
                    'status': 'renamed',
                    'row': item.row,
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
                    'row': item.row,
                }
                current_batch_ops.append(op_record)
                result.operations.append(op_record)

        # Record history if files were successfully renamed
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
                except Exception as e:
                    logger.warning("Could not record batch to history_repo: %s", e)

            if opts.history_file:
                history = load_history(opts.history_file)
                history.append(
                    {
                        'timestamp': datetime.now().isoformat(),
                        'renames': current_batch_ops,
                        'safety_adjustments': result.safety_adjustments,
                        'path_too_long_skips': result.path_too_long_skips,
                    }
                )
                save_history(history, opts.history_file)

        return result

    def undo_batch(self, history_index: int = -1, history_file: str = "rename_history.json") -> UndoResult:
        """Rolls back a batch rename entry by index, restoring original filenames and NFOs."""
        history = load_history(history_file)
        if not history and self.history_repo:
            history = self.history_repo.as_legacy_history()

        if not history:
            return UndoResult(0, ["No rename history found."])

        try:
            entry = history[history_index]
        except IndexError:
            return UndoResult(0, [f"Invalid history index: {history_index}"])

        success_count = 0
        issues: List[str] = []

        for op in reversed(entry.get('renames', [])):
            src = op.get('src')
            dst = op.get('dst')
            if not dst or not src:
                continue

            try:
                if os.path.exists(dst):
                    if not os.path.exists(src):
                        shutil.move(dst, src)
                        success_count += 1
                        # Rollback associated NFO if present
                        dst_nfo = os.path.splitext(dst)[0] + ".nfo"
                        src_nfo = os.path.splitext(src)[0] + ".nfo"
                        if os.path.exists(dst_nfo) and not os.path.exists(src_nfo):
                            shutil.move(dst_nfo, src_nfo)

                        # Clean up created subfolder if it is now empty
                        dst_dir = os.path.dirname(dst)
                        src_dir = os.path.dirname(src)
                        if dst_dir != src_dir and os.path.exists(dst_dir):
                            try:
                                if not os.listdir(dst_dir):
                                    os.rmdir(dst_dir)
                            except Exception:
                                pass
                    else:
                        issues.append(f"Original exists: {os.path.basename(src)}")
                else:
                    issues.append(f"Renamed file missing: {os.path.basename(dst)}")
            except Exception as e:
                issues.append(f"Failed to restore {os.path.basename(dst)}: {e}")

        if success_count > 0:
            if entry.get("id") and self.history_repo:
                self.history_repo.mark_undone(entry["id"])
            if os.path.exists(history_file):
                file_history = load_history(history_file)
                if 0 <= history_index < len(file_history) or (history_index == -1 and file_history):
                    file_history.pop(history_index)
                    save_history(file_history, history_file)

        return UndoResult(success_count=success_count, issues=issues)
