"""Headless Data Backup & Portable Exchange service (0 Qt)."""

from __future__ import annotations

import contextlib
import csv
import json
import os
import shutil
import sqlite3
import tempfile
import zipfile
from collections.abc import Sequence
from dataclasses import replace
from pathlib import Path
from typing import Any, cast

from clip_renamer.core.errors import NotFoundError, ValidationError
from clip_renamer.core.workspace import WorkspaceStore
from clip_renamer.domain.clip import (
    Actress,
    Clip,
    DomainValidationError,
    RenameOptions,
)
from clip_renamer.domain.identity import is_valid_clip_id
from clip_renamer.domain.template import CANONICAL_PATTERN
from clip_renamer.storage.data_dir import DataDirectory
from clip_renamer.storage.db import AppDatabase, utc_now_iso
from clip_renamer.storage.repositories import ActressRepository, ClipRepository, WorkspaceRepository
from clip_renamer.storage.settings import AppConfig, SettingsStore, atomic_write_json
from clip_renamer.version import APP_VERSION

BACKUP_SCHEMA_VERSION = 1
EXCHANGE_SCHEMA_VERSION = 1

ALL_EXCHANGE_SECTIONS: tuple[str, ...] = ("actresses", "clips", "templates", "workspaces")
VALID_EXCHANGE_SECTIONS: frozenset[str] = frozenset(ALL_EXCHANGE_SECTIONS)
VALID_EXPORT_FORMATS: frozenset[str] = frozenset({"json", "csv"})
VALID_EXPORT_SCOPES: frozenset[str] = frozenset({"all", "workspace", "selection", "query"})
VALID_CAST_MODES: frozenset[str] = frozenset({"merge", "skip", "overwrite"})
VALID_CLIP_MODES: frozenset[str] = frozenset({"skip_conflicts", "overwrite_by_id", "fill_missing"})
VALID_TEMPLATE_MODES: frozenset[str] = frozenset({"skip", "overwrite"})
VALID_WORKSPACE_MODES: frozenset[str] = frozenset({"rename", "skip", "overwrite"})

_REQUIRED_DB_TABLES: frozenset[str] = frozenset({"clips", "actresses", "workspaces", "schema_migrations"})


def _atomic_write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_name, path)
    except Exception:
        with contextlib.suppress(OSError):
            os.unlink(tmp_name)
        raise


def _atomic_write_zip_from_dir(src_dir: Path, out_zip: Path) -> None:
    out_zip.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{out_zip.name}.", suffix=".tmp", dir=str(out_zip.parent))
    os.close(fd)
    try:
        with zipfile.ZipFile(tmp_name, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            for file_path in sorted(src_dir.rglob("*")):
                if file_path.is_file():
                    arcname = file_path.relative_to(src_dir).as_posix()
                    zf.write(file_path, arcname=arcname)
        os.replace(tmp_name, out_zip)
    except Exception:
        with contextlib.suppress(OSError):
            os.unlink(tmp_name)
        raise


def _safe_extract_zip(zip_path: Path, dest_dir: Path) -> None:
    dest_resolved = dest_dir.resolve()
    with zipfile.ZipFile(zip_path, "r") as zf:
        for info in zf.infolist():
            member_path = Path(info.filename)
            if member_path.is_absolute() or ".." in member_path.parts:
                raise ValidationError(f"Unsafe path in archive: {info.filename}")
            target = (dest_resolved / member_path).resolve()
            if target != dest_resolved and dest_resolved not in target.parents:
                raise ValidationError(f"Archive path escapes target directory: {info.filename}")
            if info.is_dir():
                target.mkdir(parents=True, exist_ok=True)
            else:
                target.parent.mkdir(parents=True, exist_ok=True)
                with zf.open(info, "r") as src, open(target, "wb") as dst:
                    shutil.copyfileobj(src, dst)


def _actress_to_exchange_dict(a: Actress) -> dict[str, Any]:
    return {
        "canonical_name": a.canonical_name,
        "code": a.code,
        "aliases": list(a.aliases),
        "tmdb_id": a.tmdb_id,
        "imdb_id": a.imdb_id,
        "known_for": a.known_for,
        "biography": a.biography,
        "birthday": a.birthday,
        "place_of_birth": a.place_of_birth,
        "profile_path": a.profile_path,
        "local_photo": a.local_photo,
        "popularity": a.popularity,
        "is_favorite": a.is_favorite,
        "tags": list(a.tags),
    }


def _dedupe_ci(items: Sequence[str]) -> tuple[str, ...]:
    seen: set[str] = set()
    out: list[str] = []
    for raw in items:
        s = str(raw).strip()
        if not s:
            continue
        low = s.lower()
        if low not in seen:
            seen.add(low)
            out.append(s)
    return tuple(out)


def _parse_str_list(raw: Any, field_name: str) -> tuple[str, ...]:
    if raw is None:
        return ()
    if not isinstance(raw, list):
        raise ValidationError(f"Expected list for '{field_name}'.")
    return _dedupe_ci([str(x) for x in raw])


def _parse_optional_int(raw: Any, field_name: str) -> int | None:
    if raw is None or raw == "":
        return None
    if isinstance(raw, bool):
        raise ValidationError(f"Invalid integer for '{field_name}': {raw!r}")
    try:
        return int(raw)
    except (TypeError, ValueError) as exc:
        raise ValidationError(f"Invalid integer for '{field_name}': {raw!r}") from exc


def _parse_optional_float(raw: Any, field_name: str) -> float | None:
    if raw is None or raw == "":
        return None
    if isinstance(raw, bool):
        raise ValidationError(f"Invalid float for '{field_name}': {raw!r}")
    try:
        return float(raw)
    except (TypeError, ValueError) as exc:
        raise ValidationError(f"Invalid float for '{field_name}': {raw!r}") from exc


class DataExchangeService:
    """Cohesive service implementing Data Backup / Restore and Portable Exchange Export / Import."""

    def __init__(
        self,
        data_dir: DataDirectory,
        db: AppDatabase,
        settings_store: SettingsStore,
        clip_repo: ClipRepository,
        actress_repo: ActressRepository,
        workspace_repo: WorkspaceRepository,
        store: WorkspaceStore,
    ) -> None:
        self.data_dir = data_dir
        self.db = db
        self.settings_store = settings_store
        self.clip_repo = clip_repo
        self.actress_repo = actress_repo
        self.workspace_repo = workspace_repo
        self.store = store

    # ------------------------------------------------------------------
    # Data Backup & Restore
    # ------------------------------------------------------------------

    def create_backup(
        self,
        output_path: str | Path,
        config: AppConfig,
        *,
        include_media: bool = False,
    ) -> dict[str, Any]:
        out = Path(output_path).expanduser().resolve()
        if out.exists() and out.is_dir():
            raise ValidationError(f"Backup output path is a directory: {out}")

        counts = {
            "clips": self.clip_repo.count(),
            "actresses": len(self.actress_repo.get_all()),
            "workspaces": len(self.workspace_repo.list_all()),
        }
        media_files = 0
        with tempfile.TemporaryDirectory() as tmp_raw:
            stage = Path(tmp_raw)
            self.db.backup_to(stage / "clip_renamer.db")
            if self.data_dir.settings_path.is_file():
                # Re-serialize via AppConfig so only canonical config payload is archived
                loaded = self.settings_store.load()
                atomic_write_json(stage / "settings.json", loaded.to_dict(), fsync=False, indent=2)
            else:
                atomic_write_json(stage / "settings.json", config.to_dict(), fsync=False, indent=2)

            if include_media:
                for folder_name, src_dir in (
                    ("tmdb_photos", self.data_dir.tmdb_photos_dir),
                    ("thumbnails", self.data_dir.thumbnails_dir),
                ):
                    if src_dir.is_dir():
                        for fp in src_dir.rglob("*"):
                            if fp.is_file():
                                rel = fp.relative_to(src_dir)
                                dst = stage / "media" / folder_name / rel
                                dst.parent.mkdir(parents=True, exist_ok=True)
                                shutil.copy2(fp, dst)
                                media_files += 1

            manifest = {
                "schema_version": BACKUP_SCHEMA_VERSION,
                "format": "clip-renamer-backup",
                "app_version": APP_VERSION,
                "created_at": utc_now_iso(),
                "includes_media": bool(include_media),
                "media_files": media_files,
                "counts": counts,
            }
            atomic_write_json(stage / "manifest.json", manifest, fsync=False, indent=2)
            _atomic_write_zip_from_dir(stage, out)

        return {
            "output_path": str(out),
            "schema_version": BACKUP_SCHEMA_VERSION,
            "includes_media": bool(include_media),
            "media_files": media_files,
            "counts": counts,
            "size_bytes": out.stat().st_size,
        }

    def restore_backup(
        self,
        input_path: str | Path,
        *,
        restore_media: bool = True,
    ) -> tuple[dict[str, Any], AppConfig]:
        src = Path(input_path).expanduser().resolve()
        if not src.is_file():
            raise NotFoundError(f"Backup archive not found: {src}")
        if not zipfile.is_zipfile(src):
            raise ValidationError(f"Not a valid zip archive: {src}")

        with tempfile.TemporaryDirectory() as tmp_raw:
            stage = Path(tmp_raw)
            try:
                _safe_extract_zip(src, stage)
            except zipfile.BadZipFile as exc:
                raise ValidationError(f"Corrupt backup archive: {src}") from exc

            manifest_path = stage / "manifest.json"
            staged_db = stage / "clip_renamer.db"
            staged_settings = stage / "settings.json"
            if not manifest_path.is_file() or not staged_db.is_file():
                raise ValidationError("Backup archive is missing manifest.json or clip_renamer.db.")

            try:
                manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            except Exception as exc:
                raise ValidationError(f"Invalid backup manifest.json: {exc}") from exc
            if not isinstance(manifest, dict) or manifest.get("format") != "clip-renamer-backup":
                raise ValidationError("Archive manifest is not a valid Clip Renamer backup.")
            if manifest.get("schema_version") != BACKUP_SCHEMA_VERSION:
                raise ValidationError(f"Unsupported backup schema_version: {manifest.get('schema_version')!r}")

            # Verify SQLite integrity and required tables before touching live files
            try:
                ro_conn = sqlite3.connect(f"file:{staged_db}?mode=ro", uri=True)
                try:
                    qc = ro_conn.execute("PRAGMA quick_check").fetchone()
                    if qc is None or str(qc[0]).lower() != "ok":
                        raise ValidationError("Backup database failed SQLite integrity check.")
                    tables = {
                        str(r[0])
                        for r in ro_conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
                    }
                    missing_tables = _REQUIRED_DB_TABLES - tables
                    if missing_tables:
                        raise ValidationError(
                            f"Backup database is missing required tables: {', '.join(sorted(missing_tables))}"
                        )
                finally:
                    ro_conn.close()
            except sqlite3.Error as exc:
                raise ValidationError(f"Invalid SQLite database in backup: {exc}") from exc

            restored_config: AppConfig | None = None
            if staged_settings.is_file():
                try:
                    raw_cfg = json.loads(staged_settings.read_text(encoding="utf-8"))
                except Exception as exc:
                    raise ValidationError(f"Invalid settings.json in backup: {exc}") from exc
                if not isinstance(raw_cfg, dict):
                    raise ValidationError("Backup settings.json must be a JSON object.")
                restored_config = AppConfig.from_dict(cast(dict[str, Any], raw_cfg))

            # Save pre-restore safety backups before swapping
            pre_restore_db: str | None = None
            if self.db.db_path != ":memory:" and Path(self.db.db_path).exists():
                bak_db = self.data_dir.root / "clip_renamer.db.pre_restore.bak"
                self.db.backup_to(bak_db)
                pre_restore_db = str(bak_db)
            if self.data_dir.settings_path.is_file():
                shutil.copy2(self.data_dir.settings_path, self.data_dir.root / "settings.json.pre_restore.bak")

            # Swap database + settings + optional media caches
            self.db.replace_from_file(staged_db)
            if restored_config is not None:
                self.settings_store.save(restored_config)
            active_config = self.settings_store.load()

            media_restored = 0
            if restore_media and manifest.get("includes_media"):
                for folder_name, dst_dir in (
                    ("tmdb_photos", self.data_dir.tmdb_photos_dir),
                    ("thumbnails", self.data_dir.thumbnails_dir),
                ):
                    src_media = stage / "media" / folder_name
                    if src_media.is_dir():
                        dst_dir.mkdir(parents=True, exist_ok=True)
                        for fp in src_media.rglob("*"):
                            if fp.is_file():
                                rel = fp.relative_to(src_media)
                                target = (dst_dir / rel).resolve()
                                if dst_dir.resolve() in target.parents:
                                    target.parent.mkdir(parents=True, exist_ok=True)
                                    shutil.copy2(fp, target)
                                    media_restored += 1

            self.store._reload_from_db(emit_kind="reset")

        return (
            {
                "input_path": str(src),
                "restored_at": utc_now_iso(),
                "backup_app_version": str(manifest.get("app_version") or ""),
                "pre_restore_backup": pre_restore_db,
                "media_restored": media_restored,
                "counts": {
                    "clips": self.clip_repo.count(),
                    "actresses": len(self.actress_repo.get_all()),
                    "workspaces": len(self.workspace_repo.list_all()),
                },
            },
            active_config,
        )

    # ------------------------------------------------------------------
    # Portable Exchange Export
    # ------------------------------------------------------------------

    def _normalize_sections(self, sections: Sequence[str] | None) -> tuple[str, ...]:
        if not sections:
            return ALL_EXCHANGE_SECTIONS
        out: list[str] = []
        for raw in sections:
            sec = str(raw).strip().lower()
            if not sec:
                continue
            if sec not in VALID_EXCHANGE_SECTIONS:
                raise ValidationError(
                    f"Unknown export/import section {raw!r}; expected one of {sorted(VALID_EXCHANGE_SECTIONS)}"
                )
            if sec not in out:
                out.append(sec)
        if not out:
            raise ValidationError("At least one section must be specified.")
        return tuple(out)

    def _select_clips_for_export(
        self,
        scope: str,
        *,
        query: str = "",
        clip_ids: Sequence[str] = (),
    ) -> tuple[str, list[Clip]]:
        clean_scope = scope.strip().lower() or "all"
        if clean_scope not in VALID_EXPORT_SCOPES:
            raise ValidationError(f"Invalid scope {scope!r}; expected one of {sorted(VALID_EXPORT_SCOPES)}")
        if clip_ids and clean_scope == "all":
            clean_scope = "selection"

        if clean_scope == "all":
            return clean_scope, self.clip_repo.list_all()
        if clean_scope == "workspace":
            return clean_scope, self.store.ordered_clips()
        if clean_scope == "selection":
            if not clip_ids:
                raise ValidationError("clip_ids must be provided when scope='selection'.")
            by_id = self.clip_repo.get_many(clip_ids)
            return clean_scope, [by_id[cid] for cid in clip_ids if cid in by_id]
        # scope == "query"
        clips, _total = self.clip_repo.search(query, limit=1_000_000, offset=0)
        return clean_scope, clips

    def export_exchange(
        self,
        output_path: str | Path,
        config: AppConfig,
        *,
        format: str = "json",
        sections: Sequence[str] = ALL_EXCHANGE_SECTIONS,
        scope: str = "all",
        query: str = "",
        clip_ids: Sequence[str] = (),
        referenced_cast_only: bool = False,
    ) -> dict[str, Any]:
        fmt = format.strip().lower()
        if fmt not in VALID_EXPORT_FORMATS:
            raise ValidationError(f"Unsupported export format {format!r}; expected 'json' or 'csv'.")

        chosen_sections = self._normalize_sections(sections)
        if fmt == "csv" and (len(chosen_sections) != 1 or chosen_sections[0] not in ("actresses", "clips")):
            raise ValidationError("CSV export supports exactly one dataset at a time: 'actresses' or 'clips'.")

        out = Path(output_path).expanduser().resolve()
        if out.exists() and out.is_dir():
            raise ValidationError(f"Export output path is a directory: {out}")

        all_actresses = self.actress_repo.get_all()
        actress_by_code = {a.code.lower(): a for a in all_actresses}

        effective_scope, selected_clips = self._select_clips_for_export(scope, query=query, clip_ids=clip_ids)

        if referenced_cast_only:
            if "clips" not in chosen_sections and effective_scope == "all":
                selected_clips = self.clip_repo.list_all()
            used_codes = {code.lower() for c in selected_clips for code in c.cast}
            selected_actresses = [a for a in all_actresses if a.code.lower() in used_codes]
        else:
            selected_actresses = all_actresses

        counts: dict[str, int] = {}

        if fmt == "csv":
            target_sec = chosen_sections[0]
            if target_sec == "actresses":
                csv_text = self._render_actresses_csv(selected_actresses)
                counts["actresses"] = len(selected_actresses)
            else:
                csv_text = self._render_clips_csv(selected_clips, actress_by_code)
                counts["clips"] = len(selected_clips)
            _atomic_write_text(out, csv_text)
            return {
                "output_path": str(out),
                "format": "csv",
                "scope": effective_scope,
                "sections": list(chosen_sections),
                "counts": counts,
            }

        envelope: dict[str, Any] = {
            "schema_version": EXCHANGE_SCHEMA_VERSION,
            "format": "clip-renamer-exchange",
            "exported_at": utc_now_iso(),
            "app_version": APP_VERSION,
            "scope": effective_scope,
            "sections": list(chosen_sections),
        }

        if "actresses" in chosen_sections:
            envelope["actresses"] = [_actress_to_exchange_dict(a) for a in selected_actresses]
            counts["actresses"] = len(selected_actresses)

        if "clips" in chosen_sections:
            clip_rows: list[dict[str, Any]] = []
            for c in selected_clips:
                row = c.to_dict()
                row.pop("revision", None)
                row["cast_resolved"] = [
                    {
                        "code": code,
                        "canonical_name": (act.canonical_name if (act := actress_by_code.get(code.lower())) else code),
                        "tmdb_id": act.tmdb_id if act else None,
                    }
                    for code in c.cast
                ]
                clip_rows.append(row)
            envelope["clips"] = clip_rows
            counts["clips"] = len(clip_rows)

        if "templates" in chosen_sections:
            envelope["templates"] = dict(config.custom_templates)
            counts["templates"] = len(config.custom_templates)

        if "workspaces" in chosen_sections:
            workspaces = [self.store.workspace] if effective_scope == "workspace" else self.workspace_repo.list_all()
            ws_rows = [
                {
                    "name": ws.name,
                    "recipe": ws.recipe.to_dict(),
                    "view_state": ws.view_state,
                    "clip_ids": self.workspace_repo.get_clip_ids(ws.id),
                    "is_active": ws.is_active,
                }
                for ws in workspaces
            ]
            envelope["workspaces"] = ws_rows
            counts["workspaces"] = len(ws_rows)

        atomic_write_json(out, envelope, fsync=True, indent=2)
        return {
            "output_path": str(out),
            "format": "json",
            "scope": effective_scope,
            "sections": list(chosen_sections),
            "counts": counts,
        }

    def _render_actresses_csv(self, actresses: Sequence[Actress]) -> str:
        import io

        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow(
            [
                "code",
                "canonical_name",
                "tmdb_id",
                "imdb_id",
                "aliases",
                "known_for",
                "birthday",
                "place_of_birth",
                "is_favorite",
                "tags",
                "popularity",
                "profile_path",
                "local_photo",
                "biography",
            ]
        )
        for a in actresses:
            writer.writerow(
                [
                    a.code,
                    a.canonical_name,
                    a.tmdb_id if a.tmdb_id is not None else "",
                    a.imdb_id or "",
                    "; ".join(a.aliases),
                    a.known_for,
                    a.birthday,
                    a.place_of_birth,
                    "true" if a.is_favorite else "false",
                    "; ".join(a.tags),
                    a.popularity,
                    a.profile_path,
                    a.local_photo,
                    a.biography,
                ]
            )
        return buf.getvalue()

    def _render_clips_csv(self, clips: Sequence[Clip], actress_by_code: dict[str, Actress]) -> str:
        import io

        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow(
            [
                "clip_id",
                "filename",
                "movie_title",
                "year",
                "tmdb_movie_id",
                "media_type",
                "resolution",
                "media_format",
                "duration_sec",
                "platform",
                "standard",
                "scene_tag",
                "cast_codes",
                "cast_names",
                "size_bytes",
                "mtime",
                "missing",
                "current_path",
                "original_path",
                "original_basename",
                "updated_at",
                "last_seen_at",
            ]
        )
        for c in clips:
            resolved_names = [
                act.canonical_name if (act := actress_by_code.get(code.lower())) else code for code in c.cast
            ]
            writer.writerow(
                [
                    c.clip_id,
                    c.filename,
                    c.movie_title,
                    c.year if c.year is not None else "",
                    c.tmdb_movie_id if c.tmdb_movie_id is not None else "",
                    c.media_type,
                    c.resolution,
                    c.media_format,
                    c.duration_sec if c.duration_sec is not None else "",
                    c.platform,
                    c.standard,
                    c.scene_tag,
                    "; ".join(c.cast),
                    "; ".join(resolved_names),
                    c.size_bytes if c.size_bytes is not None else "",
                    c.mtime if c.mtime is not None else "",
                    "true" if c.missing else "false",
                    c.current_path,
                    c.original_path,
                    c.original_basename,
                    c.updated_at,
                    c.last_seen_at,
                ]
            )
        return buf.getvalue()

    # ------------------------------------------------------------------
    # Portable Exchange Import
    # ------------------------------------------------------------------

    def import_exchange(
        self,
        input_path: str | Path,
        config: AppConfig,
        *,
        sections: Sequence[str] | None = None,
        cast_mode: str = "merge",
        clip_mode: str = "skip_conflicts",
        template_mode: str = "skip",
        workspace_mode: str = "rename",
        dry_run: bool = False,
    ) -> dict[str, Any]:
        src = Path(input_path).expanduser().resolve()
        if not src.is_file():
            raise NotFoundError(f"Exchange file not found: {src}")

        if cast_mode not in VALID_CAST_MODES:
            raise ValidationError(f"Invalid cast_mode {cast_mode!r}; expected {sorted(VALID_CAST_MODES)}")
        if clip_mode not in VALID_CLIP_MODES:
            raise ValidationError(f"Invalid clip_mode {clip_mode!r}; expected {sorted(VALID_CLIP_MODES)}")
        if template_mode not in VALID_TEMPLATE_MODES:
            raise ValidationError(f"Invalid template_mode {template_mode!r}; expected {sorted(VALID_TEMPLATE_MODES)}")
        if workspace_mode not in VALID_WORKSPACE_MODES:
            raise ValidationError(
                f"Invalid workspace_mode {workspace_mode!r}; expected {sorted(VALID_WORKSPACE_MODES)}"
            )

        try:
            raw = json.loads(src.read_text(encoding="utf-8"))
        except Exception as exc:
            raise ValidationError(f"Invalid JSON in exchange file {src}: {exc}") from exc

        selected_sections = set(self._normalize_sections(sections)) if sections else set(ALL_EXCHANGE_SECTIONS)

        if isinstance(raw, list):
            # Direct seed_actresses.json compatibility
            payload: dict[str, Any] = {"schema_version": EXCHANGE_SCHEMA_VERSION, "actresses": raw}
        elif isinstance(raw, dict):
            payload = cast(dict[str, Any], raw)
            if "schema_version" in payload and payload["schema_version"] != EXCHANGE_SCHEMA_VERSION:
                raise ValidationError(f"Unsupported exchange schema_version: {payload['schema_version']!r}")
            if "format" in payload and payload["format"] != "clip-renamer-exchange":
                raise ValidationError(f"Unexpected exchange format marker: {payload['format']!r}")
        else:
            raise ValidationError("Exchange JSON must be an object envelope or a list of cast records.")

        # 1. Pre-parse and validate all requested sections before touching storage
        incoming_actresses = (
            self._parse_actresses_section(payload.get("actresses"))
            if "actresses" in selected_sections and "actresses" in payload
            else []
        )
        incoming_clips = (
            self._parse_clips_section(payload.get("clips"))
            if "clips" in selected_sections and "clips" in payload
            else []
        )
        incoming_templates = (
            self._parse_templates_section(payload.get("templates"))
            if "templates" in selected_sections and "templates" in payload
            else {}
        )
        incoming_workspaces = (
            self._parse_workspaces_section(payload.get("workspaces"))
            if "workspaces" in selected_sections and "workspaces" in payload
            else []
        )

        # 2. Plan / simulate across in-memory indices matching exact SQLite constraints
        actress_ops, actress_summary = self._plan_actress_import(incoming_actresses, cast_mode=cast_mode)
        clip_ops, clip_summary = self._plan_clip_import(incoming_clips, clip_mode=clip_mode)
        tpl_to_set, tpl_summary = self._plan_template_import(incoming_templates, config, template_mode=template_mode)

        known_clip_ids = {c.clip_id for c in self.clip_repo.list_all()}
        for op_kind, clip_obj in clip_ops:
            if op_kind in ("insert", "update"):
                known_clip_ids.add(clip_obj.clip_id)

        ws_ops, ws_summary = self._plan_workspace_import(
            incoming_workspaces,
            known_clip_ids=known_clip_ids,
            workspace_mode=workspace_mode,
        )

        report: dict[str, Any] = {
            "dry_run": bool(dry_run),
            "input_path": str(src),
            "actresses": actress_summary,
            "clips": clip_summary,
            "templates": tpl_summary,
            "workspaces": ws_summary,
        }
        if dry_run:
            return report

        # 3. Apply atomically in one SQLite transaction, then save settings and reload store
        with self.db.transaction(immediate=True):
            for _kind, actress_obj in actress_ops:
                self.actress_repo.upsert(actress_obj)

            clips_to_upsert = [clip_obj for kind, clip_obj in clip_ops if kind in ("insert", "update")]
            if clips_to_upsert:
                self.clip_repo.upsert_many(clips_to_upsert)

            for kind, ws_name, recipe, view_state, clip_ids_list, existing_id in ws_ops:
                if kind == "insert":
                    created = self.workspace_repo.create(ws_name, recipe=recipe, activate=False)
                    if view_state:
                        self.db.execute(
                            "UPDATE workspaces SET view_json = ? WHERE id = ?",
                            (json.dumps(view_state), created.id),
                        )
                    if clip_ids_list:
                        self.workspace_repo.set_clip_ids(created.id, clip_ids_list)
                elif kind == "overwrite" and existing_id is not None:
                    self.workspace_repo.update_recipe(existing_id, recipe)
                    self.db.execute(
                        "UPDATE workspaces SET view_json = ? WHERE id = ?",
                        (json.dumps(view_state), existing_id),
                    )
                    self.workspace_repo.set_clip_ids(existing_id, clip_ids_list)

        if tpl_to_set:
            config.custom_templates.update(tpl_to_set)
            self.settings_store.save(config)

        self.store._reload_from_db(emit_kind="reset")
        return report

    def _parse_actresses_section(self, raw: Any) -> list[Actress]:
        if raw is None:
            return []
        if not isinstance(raw, list):
            raise ValidationError("Exchange 'actresses' section must be a list.")
        out: list[Actress] = []
        for idx, item in enumerate(raw):
            if not isinstance(item, dict):
                raise ValidationError(f"Actress entry at index {idx} must be an object.")
            name = str(item.get("canonical_name") or "").strip()
            code = str(item.get("code") or "").strip()
            if not name or not code:
                raise ValidationError(f"Actress entry at index {idx} requires non-empty 'canonical_name' and 'code'.")
            out.append(
                Actress(
                    id=None,
                    canonical_name=name,
                    code=code,
                    tmdb_id=_parse_optional_int(item.get("tmdb_id"), f"actresses[{idx}].tmdb_id"),
                    imdb_id=(str(item["imdb_id"]).strip() or None) if item.get("imdb_id") is not None else None,
                    aliases=_parse_str_list(item.get("aliases"), f"actresses[{idx}].aliases"),
                    known_for=str(item.get("known_for") or "").strip(),
                    biography=str(item.get("biography") or "").strip(),
                    birthday=str(item.get("birthday") or "").strip(),
                    place_of_birth=str(item.get("place_of_birth") or "").strip(),
                    profile_path=str(item.get("profile_path") or "").strip(),
                    local_photo=str(item.get("local_photo") or "").strip(),
                    popularity=float(
                        _parse_optional_float(item.get("popularity"), f"actresses[{idx}].popularity") or 0.0
                    ),
                    is_favorite=bool(item.get("is_favorite", False)),
                    tags=_parse_str_list(item.get("tags"), f"actresses[{idx}].tags"),
                )
            )
        return out

    def _parse_clips_section(self, raw: Any) -> list[Clip]:
        if raw is None:
            return []
        if not isinstance(raw, list):
            raise ValidationError("Exchange 'clips' section must be a list.")
        out: list[Clip] = []
        now = utc_now_iso()
        for idx, item in enumerate(raw):
            if not isinstance(item, dict):
                raise ValidationError(f"Clip entry at index {idx} must be an object.")
            cid = str(item.get("clip_id") or "").strip()
            if not is_valid_clip_id(cid):
                raise ValidationError(f"Clip entry at index {idx} has invalid clip_id: {cid!r}")
            current_path = str(item.get("current_path") or "").strip()
            filename = str(item.get("filename") or (os.path.basename(current_path) if current_path else "")).strip()
            if not current_path:
                if not filename:
                    raise ValidationError(f"Clip entry at index {idx} requires 'current_path' or 'filename'.")
                current_path = filename
            original_path = str(item.get("original_path") or current_path).strip()
            original_basename = str(item.get("original_basename") or os.path.splitext(filename)[0]).strip()
            try:
                clip = Clip(
                    clip_id=cid,
                    current_path=current_path,
                    original_path=original_path,
                    original_basename=original_basename,
                    filename=filename,
                    movie_title=str(item.get("movie_title") or "").strip(),
                    year=_parse_optional_int(item.get("year"), f"clips[{idx}].year"),
                    tmdb_movie_id=_parse_optional_int(item.get("tmdb_movie_id"), f"clips[{idx}].tmdb_movie_id"),
                    media_type=str(item.get("media_type") or "").strip(),
                    resolution=str(item.get("resolution") or "").strip(),
                    media_format=str(item.get("media_format") or "").strip(),
                    duration_sec=_parse_optional_float(item.get("duration_sec"), f"clips[{idx}].duration_sec"),
                    platform=str(item.get("platform") or "").strip(),
                    standard=str(item.get("standard") or "").strip(),
                    scene_tag=str(item.get("scene_tag") or "").strip(),
                    cast=_parse_str_list(item.get("cast"), f"clips[{idx}].cast"),
                    size_bytes=_parse_optional_int(item.get("size_bytes"), f"clips[{idx}].size_bytes"),
                    mtime=_parse_optional_float(item.get("mtime"), f"clips[{idx}].mtime"),
                    missing=bool(item.get("missing", False)),
                    updated_at=str(item.get("updated_at") or now),
                    last_seen_at=str(item.get("last_seen_at") or now),
                )
            except DomainValidationError as exc:
                raise ValidationError(f"clips[{idx}]: {exc}", details={"field": exc.field_name}) from exc
            out.append(clip)
        return out

    def _parse_templates_section(self, raw: Any) -> dict[str, str]:
        if raw is None:
            return {}
        if not isinstance(raw, dict):
            raise ValidationError("Exchange 'templates' section must be an object mapping name -> pattern.")
        out: dict[str, str] = {}
        for k, v in raw.items():
            name = str(k).strip()
            pat = str(v or "").strip()
            if not name or not pat:
                raise ValidationError(f"Invalid template entry {k!r}: name and pattern must be non-empty.")
            out[name] = pat
        return out

    def _parse_workspaces_section(self, raw: Any) -> list[dict[str, Any]]:
        if raw is None:
            return []
        if not isinstance(raw, list):
            raise ValidationError("Exchange 'workspaces' section must be a list.")
        out: list[dict[str, Any]] = []
        for idx, item in enumerate(raw):
            if not isinstance(item, dict):
                raise ValidationError(f"Workspace entry at index {idx} must be an object.")
            name = str(item.get("name") or "").strip()
            if not name:
                raise ValidationError(f"Workspace entry at index {idx} requires a non-empty 'name'.")
            recipe_raw = item.get("recipe")
            recipe = (
                RenameOptions.from_dict(cast(dict[str, Any], recipe_raw), CANONICAL_PATTERN)
                if isinstance(recipe_raw, dict)
                else RenameOptions(template_pattern=CANONICAL_PATTERN)
            )
            view_raw = item.get("view_state")
            view_state = cast(dict[str, Any], view_raw) if isinstance(view_raw, dict) else {}
            clip_ids = list(_parse_str_list(item.get("clip_ids"), f"workspaces[{idx}].clip_ids"))
            out.append(
                {
                    "name": name,
                    "recipe": recipe,
                    "view_state": view_state,
                    "clip_ids": clip_ids,
                }
            )
        return out

    def _plan_actress_import(
        self,
        incoming: Sequence[Actress],
        *,
        cast_mode: str,
    ) -> tuple[list[tuple[str, Actress]], dict[str, Any]]:
        existing_all = self.actress_repo.get_all()
        # Use synthetic negative tokens for planned inserts so intra-batch collisions are caught cleanly
        next_synth_id = -1
        by_key_id: dict[Any, Actress] = {}
        by_code: dict[str, Any] = {}
        by_name: dict[str, Any] = {}
        by_tmdb: dict[int, Any] = {}

        def _index(key_id: Any, a: Actress) -> None:
            by_key_id[key_id] = a
            by_code[a.code.lower()] = key_id
            by_name[a.canonical_name.lower()] = key_id
            if a.tmdb_id is not None:
                by_tmdb[a.tmdb_id] = key_id

        for a in existing_all:
            assert a.id is not None
            _index(a.id, a)

        ops: list[tuple[str, Actress]] = []
        imported = 0
        merged = 0
        overwritten = 0
        skipped = 0
        conflicts: list[dict[str, Any]] = []

        for inc in incoming:
            matched_keys: list[Any] = []
            if inc.tmdb_id is not None and inc.tmdb_id in by_tmdb:
                matched_keys.append(by_tmdb[inc.tmdb_id])
            if inc.code.lower() in by_code:
                matched_keys.append(by_code[inc.code.lower()])
            if inc.canonical_name.lower() in by_name:
                matched_keys.append(by_name[inc.canonical_name.lower()])

            unique_keys = list(dict.fromkeys(matched_keys))
            if len(unique_keys) > 1:
                conflicts.append(
                    {
                        "code": inc.code,
                        "canonical_name": inc.canonical_name,
                        "tmdb_id": inc.tmdb_id,
                        "reason": "matches multiple existing cast records across code/name/tmdb_id",
                    }
                )
                skipped += 1
                continue

            if not unique_keys:
                synth = next_synth_id
                next_synth_id -= 1
                _index(synth, inc)
                ops.append(("insert", inc))
                imported += 1
                continue

            key_id = unique_keys[0]
            cur = by_key_id[key_id]
            if cast_mode == "skip":
                skipped += 1
                continue

            if cast_mode == "merge":
                extra_aliases = list(cur.aliases) + list(inc.aliases)
                if inc.canonical_name.lower() != cur.canonical_name.lower():
                    extra_aliases.append(inc.canonical_name)
                if inc.code.lower() != cur.code.lower():
                    extra_aliases.append(inc.code)
                updated = replace(
                    cur,
                    tmdb_id=cur.tmdb_id if cur.tmdb_id is not None else inc.tmdb_id,
                    imdb_id=cur.imdb_id or inc.imdb_id,
                    aliases=_dedupe_ci(extra_aliases),
                    known_for=cur.known_for or inc.known_for,
                    biography=cur.biography or inc.biography,
                    birthday=cur.birthday or inc.birthday,
                    place_of_birth=cur.place_of_birth or inc.place_of_birth,
                    profile_path=cur.profile_path or inc.profile_path,
                    local_photo=cur.local_photo or inc.local_photo,
                    popularity=cur.popularity if cur.popularity > 0 else inc.popularity,
                    tags=_dedupe_ci(list(cur.tags) + list(inc.tags)),
                )
                # Keep cur.id (None if synthetic insert earlier in same batch)
                _index(key_id, updated)
                ops.append(("merge", updated))
                merged += 1
            else:
                # overwrite: verify new code/name/tmdb_id don't collide with another row
                updated = replace(inc, id=cur.id)
                # Remove old index entries for key_id before re-indexing
                by_code.pop(cur.code.lower(), None)
                by_name.pop(cur.canonical_name.lower(), None)
                if cur.tmdb_id is not None:
                    by_tmdb.pop(cur.tmdb_id, None)
                _index(key_id, updated)
                ops.append(("overwrite", updated))
                overwritten += 1

        return ops, {
            "imported": imported,
            "merged": merged,
            "overwritten": overwritten,
            "skipped": skipped,
            "conflicts": conflicts,
        }

    def _plan_clip_import(
        self,
        incoming: Sequence[Clip],
        *,
        clip_mode: str,
    ) -> tuple[list[tuple[str, Clip]], dict[str, Any]]:
        existing_all = self.clip_repo.list_all()
        by_id: dict[str, Clip] = {c.clip_id: c for c in existing_all}
        by_path: dict[str, str] = {c.path_key: c.clip_id for c in existing_all}

        ops: list[tuple[str, Clip]] = []
        imported = 0
        updated = 0
        skipped = 0
        missing_marked = 0
        conflicts: list[dict[str, Any]] = []

        for inc in incoming:
            exists_on_disk = bool(inc.current_path) and os.path.isfile(inc.current_path)
            existing_by_id = by_id.get(inc.clip_id)
            path_owner_id = by_path.get(inc.path_key)

            if existing_by_id is None:
                if path_owner_id is not None and path_owner_id != inc.clip_id:
                    conflicts.append(
                        {
                            "clip_id": inc.clip_id,
                            "path": inc.current_path,
                            "existing_clip_id": path_owner_id,
                            "reason": "path_key already owned by a different clip_id",
                        }
                    )
                    skipped += 1
                    continue
                is_missing = not exists_on_disk
                if is_missing:
                    missing_marked += 1
                prepared = replace(inc, missing=is_missing)
                by_id[prepared.clip_id] = prepared
                by_path[prepared.path_key] = prepared.clip_id
                ops.append(("insert", prepared))
                imported += 1
                continue

            # clip_id already exists
            if clip_mode == "skip_conflicts":
                skipped += 1
                continue

            if clip_mode == "fill_missing":
                merged_clip = replace(
                    existing_by_id,
                    movie_title=existing_by_id.movie_title or inc.movie_title,
                    year=existing_by_id.year if existing_by_id.year is not None else inc.year,
                    tmdb_movie_id=(
                        existing_by_id.tmdb_movie_id if existing_by_id.tmdb_movie_id is not None else inc.tmdb_movie_id
                    ),
                    media_type=existing_by_id.media_type or inc.media_type,
                    resolution=existing_by_id.resolution or inc.resolution,
                    media_format=existing_by_id.media_format or inc.media_format,
                    duration_sec=(
                        existing_by_id.duration_sec if existing_by_id.duration_sec is not None else inc.duration_sec
                    ),
                    platform=existing_by_id.platform or inc.platform,
                    standard=existing_by_id.standard or inc.standard,
                    scene_tag=existing_by_id.scene_tag or inc.scene_tag,
                    cast=existing_by_id.cast or inc.cast,
                    revision=existing_by_id.revision + 1,
                    updated_at=utc_now_iso(),
                )
                by_id[merged_clip.clip_id] = merged_clip
                ops.append(("update", merged_clip))
                updated += 1
                continue

            # overwrite_by_id
            if path_owner_id is not None and path_owner_id != inc.clip_id:
                conflicts.append(
                    {
                        "clip_id": inc.clip_id,
                        "path": inc.current_path,
                        "existing_clip_id": path_owner_id,
                        "reason": "target path_key already owned by a different clip_id",
                    }
                )
                skipped += 1
                continue

            local_exists = bool(existing_by_id.current_path) and os.path.isfile(existing_by_id.current_path)
            if exists_on_disk:
                target_path, target_filename, is_missing = inc.current_path, inc.filename, False
            elif local_exists:
                target_path, target_filename, is_missing = existing_by_id.current_path, existing_by_id.filename, False
            else:
                target_path, target_filename, is_missing = inc.current_path, inc.filename, True
                missing_marked += 1

            by_path.pop(existing_by_id.path_key, None)
            overwritten_clip = replace(
                inc,
                current_path=target_path,
                filename=target_filename,
                missing=is_missing,
                revision=existing_by_id.revision + 1,
                updated_at=utc_now_iso(),
            )
            by_id[overwritten_clip.clip_id] = overwritten_clip
            by_path[overwritten_clip.path_key] = overwritten_clip.clip_id
            ops.append(("update", overwritten_clip))
            updated += 1

        return ops, {
            "imported": imported,
            "updated": updated,
            "skipped": skipped,
            "missing_marked": missing_marked,
            "conflicts": conflicts,
        }

    def _plan_template_import(
        self,
        incoming: dict[str, str],
        config: AppConfig,
        *,
        template_mode: str,
    ) -> tuple[dict[str, str], dict[str, int]]:
        to_set: dict[str, str] = {}
        imported = 0
        overwritten = 0
        skipped = 0
        for name, pat in incoming.items():
            if name in config.custom_templates:
                if template_mode == "overwrite":
                    to_set[name] = pat
                    overwritten += 1
                else:
                    skipped += 1
            else:
                to_set[name] = pat
                imported += 1
        return to_set, {"imported": imported, "overwritten": overwritten, "skipped": skipped}

    def _plan_workspace_import(
        self,
        incoming: Sequence[dict[str, Any]],
        *,
        known_clip_ids: set[str],
        workspace_mode: str,
    ) -> tuple[list[tuple[str, str, RenameOptions, dict[str, Any], list[str], int | None]], dict[str, Any]]:
        existing_by_name = {ws.name.lower(): ws for ws in self.workspace_repo.list_all()}
        used_names = set(existing_by_name.keys())

        ops: list[tuple[str, str, RenameOptions, dict[str, Any], list[str], int | None]] = []
        imported = 0
        overwritten = 0
        renamed = 0
        skipped = 0
        unresolved: list[dict[str, Any]] = []

        for ws_item in incoming:
            raw_name = str(ws_item["name"])
            recipe: RenameOptions = ws_item["recipe"]
            view_state: dict[str, Any] = ws_item["view_state"]
            raw_cids: list[str] = list(ws_item["clip_ids"])
            valid_cids = [cid for cid in raw_cids if cid in known_clip_ids]
            missing_cids = [cid for cid in raw_cids if cid not in known_clip_ids]

            existing = existing_by_name.get(raw_name.lower())
            if existing is not None:
                if workspace_mode == "skip":
                    skipped += 1
                    continue
                if workspace_mode == "overwrite":
                    ops.append(("overwrite", raw_name, recipe, view_state, valid_cids, existing.id))
                    overwritten += 1
                    if missing_cids:
                        unresolved.append({"workspace": raw_name, "missing_clip_ids": missing_cids})
                    continue
                # workspace_mode == "rename"
                candidate = f"{raw_name} (Imported)"
                idx = 2
                while candidate.lower() in used_names:
                    candidate = f"{raw_name} (Imported {idx})"
                    idx += 1
                used_names.add(candidate.lower())
                ops.append(("insert", candidate, recipe, view_state, valid_cids, None))
                renamed += 1
                if missing_cids:
                    unresolved.append({"workspace": candidate, "missing_clip_ids": missing_cids})
                continue

            if raw_name.lower() in used_names:
                candidate = f"{raw_name} (Imported)"
                idx = 2
                while candidate.lower() in used_names:
                    candidate = f"{raw_name} (Imported {idx})"
                    idx += 1
                target_name = candidate
                renamed += 1
            else:
                target_name = raw_name
                imported += 1
            used_names.add(target_name.lower())
            ops.append(("insert", target_name, recipe, view_state, valid_cids, None))
            if missing_cids:
                unresolved.append({"workspace": target_name, "missing_clip_ids": missing_cids})

        return ops, {
            "imported": imported,
            "overwritten": overwritten,
            "renamed": renamed,
            "skipped": skipped,
            "unresolved_clips": unresolved,
        }
