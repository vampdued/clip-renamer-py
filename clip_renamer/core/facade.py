"""ClipRenamerCore facade + lightweight @command metadata (replaces control_plane.py, registry.py, dispatcher.py)."""

from __future__ import annotations

import inspect
import threading
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, TypeVar

from clip_renamer.core.catalog import ActressCatalog
from clip_renamer.core.enrichment import ClipEnrichment, TmdbClient, TmdbTransport
from clip_renamer.core.errors import ConfirmationRequiredError, ExternalServiceError, ValidationError
from clip_renamer.core.exchange import ALL_EXCHANGE_SECTIONS, DataExchangeService
from clip_renamer.core.media import FfprobeInspector, MediaProber
from clip_renamer.core.renamer import RenameExecutor, RenamePlanner
from clip_renamer.core.updater import RELEASES_HTML_URL, UpdaterService, UpdateTransport
from clip_renamer.core.workspace import WorkspaceStore
from clip_renamer.domain.clip import Actress, ClipEdit, DomainValidationError, RenameOptions
from clip_renamer.domain.template import FACTORY_PRESETS
from clip_renamer.storage.data_dir import DataDirectory, resolve_data_directory
from clip_renamer.storage.db import AppDatabase, ensure_seed_actresses
from clip_renamer.storage.repositories import (
    ActressRepository,
    ClipRepository,
    JournalRepository,
    TmdbCacheRepository,
    WorkspaceRepository,
)
from clip_renamer.storage.settings import AppConfig, SettingsStore
from clip_renamer.version import APP_VERSION

F = TypeVar("F", bound=Callable[..., Any])


@dataclass(frozen=True, slots=True)
class CommandSpec:
    """Co-located metadata driving both CLI subcommands and MCP tools without exec() or registry tables."""

    name: str
    method_name: str
    description: str
    mutates: bool = False
    confirm: bool = False


def command(name: str, *, mutates: bool = False, confirm: bool = False) -> Callable[[F], F]:
    """Attach command metadata directly to a ClipRenamerCore method."""

    def _decorator(fn: F) -> F:
        doc = (inspect.getdoc(fn) or name).splitlines()[0]
        fn._command_spec = CommandSpec(  # type: ignore[attr-defined]
            name=name, method_name=fn.__name__, description=doc, mutates=mutates, confirm=confirm
        )
        return fn

    return _decorator


class NullTmdbTransport:
    """Offline fallback transport when no TMDB credentials or HTTP adapter are injected."""

    def has_credentials(self) -> bool:
        return False

    def get_json(self, path: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        return {"results": []}

    def download_image(self, image_path: str, size: str = "w185") -> bytes | None:
        return None


class NullUpdateTransport:
    """Offline fallback transport when no GitHub HTTP adapter is injected."""

    def fetch_latest_release(self) -> dict[str, Any]:
        return {
            "tag_name": f"v{APP_VERSION}",
            "html_url": RELEASES_HTML_URL,
            "body": "",
            "published_at": "",
            "draft": False,
            "prerelease": False,
            "assets": [],
        }

    def fetch_text(self, url: str) -> str:
        raise ExternalServiceError("Update transport is unavailable offline.")

    def download_file(
        self,
        url: str,
        dest_path: Path,
        *,
        on_progress: Callable[[int, int], None] | None = None,
        cancel_event: threading.Event | None = None,
    ) -> Path:
        raise ExternalServiceError("Update transport is unavailable offline.")


class ClipRenamerCore:
    """Single deep application facade shared identically by GUI, CLI, and MCP."""

    def __init__(
        self,
        *,
        data_dir: DataDirectory | None = None,
        db: AppDatabase | None = None,
        settings_store: SettingsStore | None = None,
        tmdb_transport: TmdbTransport | None = None,
        update_transport: UpdateTransport | None = None,
        media_prober: MediaProber | None = None,
        seed_if_empty: bool = True,
    ) -> None:
        self.data_dir = (data_dir or resolve_data_directory()).ensure_exists()
        self.settings_store = settings_store or SettingsStore(self.data_dir.settings_path)
        self.config: AppConfig = self.settings_store.load()
        self.db = db or AppDatabase(self.data_dir.db_path)
        if seed_if_empty and not self.db.read_only:
            ensure_seed_actresses(self.db)

        self.clip_repo = ClipRepository(self.db)
        self.workspace_repo = WorkspaceRepository(self.db)
        self.actress_repo = ActressRepository(self.db)
        self.tmdb_cache = TmdbCacheRepository(self.db)
        self.journal_repo = JournalRepository(self.db)

        self.catalog = ActressCatalog(self.actress_repo)
        self.prober: MediaProber = media_prober or FfprobeInspector(self.data_dir.thumbnails_dir)
        self.tmdb = TmdbClient(
            tmdb_transport or NullTmdbTransport(),
            self.tmdb_cache,
            catalog=self.catalog,
            photos_dir=self.data_dir.tmdb_photos_dir,
        )
        self.enrichment = ClipEnrichment(self.tmdb)
        self.updater = UpdaterService(update_transport or NullUpdateTransport())
        self.planner = RenamePlanner(self.catalog)
        self.executor = RenameExecutor(self.clip_repo, self.journal_repo)
        self.store = WorkspaceStore(
            self.db,
            self.clip_repo,
            self.workspace_repo,
            self.journal_repo,
            self.catalog,
            self.planner,
            self.executor,
        )
        self.exchange = DataExchangeService(
            self.data_dir,
            self.db,
            self.settings_store,
            self.clip_repo,
            self.actress_repo,
            self.workspace_repo,
            self.store,
        )

    def close(self) -> None:
        self.db.close()

    @classmethod
    def command_specs(cls) -> list[CommandSpec]:
        specs: list[CommandSpec] = []
        for attr in dir(cls):
            member = getattr(cls, attr, None)
            spec = getattr(member, "_command_spec", None)
            if isinstance(spec, CommandSpec):
                specs.append(spec)
        specs.sort(key=lambda s: s.name)
        return specs

    def invoke_command(self, command_name: str, /, *, confirm: bool = False, **kwargs: Any) -> dict[str, Any]:
        """Single dispatch funnel enforcing confirm gates for CLI/MCP."""
        spec = next((s for s in self.command_specs() if s.name == command_name), None)
        if spec is None:
            raise ValidationError(f"Unknown command: {command_name}")
        if spec.confirm and not confirm and not kwargs.get("dry_run", False):
            raise ConfirmationRequiredError(
                f"Command '{command_name}' requires explicit confirmation (--yes / confirm=true)."
            )
        method = getattr(self, spec.method_name)
        try:
            return method(**kwargs)
        except DomainValidationError as exc:
            raise ValidationError(str(exc), details={"field": exc.field_name}) from exc

    # --- Workspaces ---

    @command("workspace.list")
    def cmd_workspace_list(self) -> dict[str, Any]:
        """List all SQLite-backed workspaces and identify the active workspace."""
        workspaces = self.store.list_workspaces()
        return {
            "active_id": self.store.workspace.id,
            "workspaces": [
                {
                    "id": w.id,
                    "name": w.name,
                    "is_active": w.is_active,
                    "recipe": w.recipe.to_dict(),
                    "updated_at": w.updated_at,
                }
                for w in workspaces
            ],
        }

    @command("workspace.create", mutates=True)
    def cmd_workspace_create(self, name: str, activate: bool = True) -> dict[str, Any]:
        """Create a new workspace and optionally make it active."""
        ws = self.store.create_workspace(name, activate=activate)
        return {"id": ws.id, "name": ws.name, "is_active": ws.is_active}

    @command("workspace.switch", mutates=True)
    def cmd_workspace_switch(self, workspace_id: int) -> dict[str, Any]:
        """Switch the active workspace by ID."""
        ws = self.store.switch_workspace(workspace_id)
        return {"id": ws.id, "name": ws.name, "clip_count": len(self.store.clip_ids)}

    @command("workspace.recipe", mutates=True)
    def cmd_workspace_recipe(
        self,
        template_pattern: str = "",
        template_preset: str = "",
        collision_strategy: str = "",
        generate_nfo: bool | None = None,
        include_media_format: bool | None = None,
    ) -> dict[str, Any]:
        """Update the active workspace's naming recipe."""
        cur = self.store.workspace.recipe
        pat = template_pattern or (
            FACTORY_PRESETS.get(template_preset, cur.template_pattern) if template_preset else cur.template_pattern
        )
        strat = collision_strategy or cur.collision_strategy
        if strat not in ("ask", "skip", "suffix", "overwrite"):
            raise ValidationError(f"Invalid collision_strategy: {strat}")
        updated = RenameOptions(
            template_pattern=pat,
            template_preset=template_preset or cur.template_preset,
            collision_strategy=strat,  # type: ignore[arg-type]
            generate_nfo=cur.generate_nfo if generate_nfo is None else generate_nfo,
            include_media_format=cur.include_media_format if include_media_format is None else include_media_format,
        )
        ws = self.store.update_recipe(updated)
        return {"workspace_id": ws.id, "recipe": ws.recipe.to_dict()}

    # --- Clips ---

    @command("clips.list")
    def cmd_clips_list(self) -> dict[str, Any]:
        """List all clips staged in the active workspace with their pure derived previews."""
        items: list[dict[str, Any]] = []
        for clip in self.store.ordered_clips():
            row = clip.to_dict()
            prev = self.store.get_preview(clip.clip_id)
            row["preview_name"] = prev.proposed_name if prev else ""
            row["preview_status"] = prev.status if prev else ""
            items.append(row)
        return {"workspace_id": self.store.workspace.id, "count": len(items), "clips": items}

    @command("clips.stage", mutates=True)
    def cmd_clips_stage(self, paths: Sequence[str], actor: str = "cli") -> dict[str, Any]:
        """Stage file paths or folders into the active workspace."""
        staged = self.store.stage_files(paths, actor=actor)
        return {"staged": len(staged), "clip_ids": [c.clip_id for c in staged]}

    @command("clips.remove", mutates=True)
    def cmd_clips_remove(self, clip_ids: Sequence[str], actor: str = "cli") -> dict[str, Any]:
        """Remove clips from the active workspace without deleting their Clip Records."""
        removed = self.store.remove_clips(clip_ids, actor=actor)
        return {"removed": removed}

    @command("clips.edit", mutates=True)
    def cmd_clips_edit(
        self,
        clip_ids: Sequence[str],
        movie_title: str | None = None,
        year: int | None = None,
        platform: str | None = None,
        standard: str | None = None,
        scene_tag: str | None = None,
        cast: Sequence[str] | None = None,
        actor: str = "cli",
    ) -> dict[str, Any]:
        """Apply validated metadata edits to one or more clips and record one CommandJournal entry."""
        patch: dict[str, Any] = {}
        if movie_title is not None:
            patch["movie_title"] = movie_title
        if year is not None:
            patch["year"] = year
        if platform is not None:
            patch["platform"] = platform
        if standard is not None:
            patch["standard"] = standard
        if scene_tag is not None:
            patch["scene_tag"] = scene_tag
        if cast is not None:
            patch["cast"] = list(cast)
        edit = ClipEdit.from_patch_dict(patch)
        updated = self.store.edit_clips({cid: edit for cid in clip_ids}, actor=actor)
        return {"updated": len(updated), "clips": [c.to_dict() for c in updated]}

    @command("clips.search")
    def cmd_clips_search(self, query: str = "", limit: int = 100, offset: int = 0) -> dict[str, Any]:
        """Search the full SQLite clip library using FTS5."""
        clips, total = self.clip_repo.search(query, limit=limit, offset=offset)
        return {"total": total, "clips": [c.to_dict() for c in clips]}

    # --- Rename ---

    @command("rename.plan")
    def cmd_rename_plan(self, check_disk: bool = True) -> dict[str, Any]:
        """Compute a dry-run RenamePlan for the active workspace."""
        plan = self.store.plan_rename(check_disk=check_disk)
        return {
            "workspace_id": plan.workspace_id,
            "counts": plan.counts,
            "items": [
                {
                    "clip_id": it.clip_id,
                    "src_path": it.src_path,
                    "dst_path": it.dst_path,
                    "proposed_name": it.proposed_name,
                    "status": it.status,
                    "reason": it.reason,
                }
                for it in plan.items
            ],
        }

    @command("rename.execute", mutates=True, confirm=True)
    def cmd_rename_execute(self, actor: str = "cli") -> dict[str, Any]:
        """Execute pending renames in the active workspace and record a CommandJournal batch."""
        res = self.store.execute_rename(actor=actor)
        return {
            "journal_id": res.journal_id,
            "renamed": res.renamed,
            "skipped": res.skipped,
            "errors": list(res.errors),
        }

    # --- Journal (Unified Undo / Redo / History) ---

    @command("journal.list")
    def cmd_journal_list(self, limit: int = 50) -> dict[str, Any]:
        """List recent CommandJournal entries for the active workspace."""
        entries = self.store.recent_journal(limit=limit)
        return {
            "entries": [
                {
                    "id": e.id,
                    "kind": e.kind,
                    "actor": e.actor,
                    "summary": e.summary,
                    "state": e.state,
                    "created_at": e.created_at,
                    "item_count": len(e.rename_items),
                }
                for e in entries
            ]
        }

    @command("journal.undo", mutates=True, confirm=True)
    def cmd_journal_undo(self, journal_id: int | None = None) -> dict[str, Any]:
        """Undo the latest or specified CommandJournal entry."""
        res = self.store.undo(journal_id)
        return {
            "journal_id": res.journal_id,
            "reverted": res.reverted,
            "skipped": res.skipped,
            "errors": list(res.errors),
        }

    @command("journal.redo", mutates=True, confirm=True)
    def cmd_journal_redo(self, journal_id: int | None = None) -> dict[str, Any]:
        """Redo / re-apply the latest or specified undone CommandJournal entry."""
        res = self.store.redo(journal_id)
        return {
            "journal_id": res.journal_id,
            "reverted": res.reverted,
            "skipped": res.skipped,
            "errors": list(res.errors),
        }

    # --- Catalog & Templates ---

    @command("catalog.list")
    def cmd_catalog_list(self, query: str = "", limit: int = 50) -> dict[str, Any]:
        """Search or list actresses in the codebook."""
        items = self.catalog.search(query, limit=limit) if query else self.catalog.list_all()[:limit]
        return {"count": len(items), "actresses": [a.to_dict() for a in items]}

    @command("catalog.upsert", mutates=True)
    def cmd_catalog_upsert(
        self,
        canonical_name: str,
        code: str,
        aliases: Sequence[str] = (),
        tmdb_id: int | None = None,
    ) -> dict[str, Any]:
        """Create or update an actress entry in the codebook."""
        saved = self.catalog.upsert(
            Actress(
                id=None,
                canonical_name=canonical_name.strip(),
                code=code.strip(),
                aliases=tuple(aliases),
                tmdb_id=tmdb_id,
            )
        )
        return saved.to_dict()

    @command("templates.list")
    def cmd_templates_list(self) -> dict[str, Any]:
        """List built-in and custom naming template presets."""
        return {
            "active_preset": self.store.workspace.recipe.template_preset,
            "active_pattern": self.store.workspace.recipe.template_pattern,
            "factory_presets": dict(FACTORY_PRESETS),
            "custom_presets": dict(self.config.custom_templates),
        }

    @command("update.check")
    def cmd_update_check(self, respect_skip: bool = False) -> dict[str, Any]:
        """Check GitHub Releases for a newer stable Clip Renamer version."""
        result = self.updater.check_for_updates(self.config, respect_skip=respect_skip)
        self.settings_store.save(self.config)
        return result.to_dict()

    # --- Data Backup & Portable Exchange ---

    @command("backup.create")
    def cmd_backup_create(self, output_path: str, include_media: bool = False) -> dict[str, Any]:
        """Create a disaster-recovery Data Backup (.zip) of clip_renamer.db and settings.json."""
        return self.exchange.create_backup(output_path, self.config, include_media=include_media)

    @command("backup.restore", mutates=True, confirm=True)
    def cmd_backup_restore(self, input_path: str, restore_media: bool = True) -> dict[str, Any]:
        """Restore the Data Directory from a Data Backup (.zip) after saving .pre_restore.bak copies."""
        report, restored_config = self.exchange.restore_backup(input_path, restore_media=restore_media)
        self.config = restored_config
        return report

    @command("exchange.export")
    def cmd_exchange_export(
        self,
        output_path: str,
        format: str = "json",
        sections: Sequence[str] = ALL_EXCHANGE_SECTIONS,
        scope: str = "all",
        query: str = "",
        clip_ids: Sequence[str] = (),
        referenced_cast_only: bool = False,
    ) -> dict[str, Any]:
        """Export Cast, Clips, Templates, and/or Workspaces to Portable Exchange JSON or CSV."""
        return self.exchange.export_exchange(
            output_path,
            self.config,
            format=format,
            sections=sections,
            scope=scope,
            query=query,
            clip_ids=clip_ids,
            referenced_cast_only=referenced_cast_only,
        )

    @command("exchange.import", mutates=True, confirm=True)
    def cmd_exchange_import(
        self,
        input_path: str,
        sections: Sequence[str] = (),
        cast_mode: str = "merge",
        clip_mode: str = "skip_conflicts",
        template_mode: str = "skip",
        workspace_mode: str = "rename",
        dry_run: bool = False,
    ) -> dict[str, Any]:
        """Import Cast, Clips, Templates, and/or Workspaces from a Portable Exchange JSON file."""
        return self.exchange.import_exchange(
            input_path,
            self.config,
            sections=sections or None,
            cast_mode=cast_mode,
            clip_mode=clip_mode,
            template_mode=template_mode,
            workspace_mode=workspace_mode,
            dry_run=dry_run,
        )
