#!/usr/bin/env python3
"""Capture comprehensive Light and Dark UI screenshots of Video Clip Renamer Pro.

Renders all major screens, dialogs, open menus/dropdowns, and interactive states
using an isolated temporary Data Directory (never touches your real database or
media files), saves compressed high-quality JPGs into `<output>/light/` and
`<output>/dark/`, and writes `<output>/index.html` for side-by-side inspection.

Usage:
    uv run python tools/capture_ui_screenshots.py
    uv run python tools/capture_ui_screenshots.py --output screenshots --quality 88
    uv run python tools/capture_ui_screenshots.py --themes light dark --only main menus dialogs
"""

from __future__ import annotations

import argparse
import html
import os
import sys
import gc
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

# Allow running either from repo root (`uv run python tools/capture_ui_screenshots.py`)
# or as a standalone script copied into the repo root.
_SCRIPT_DIR = Path(__file__).resolve().parent
_REPO_ROOT = _SCRIPT_DIR.parent if _SCRIPT_DIR.name == "tools" else _SCRIPT_DIR
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))


def _ensure_qt_app():
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance()
    if app is None:
        QApplication.setHighDpiScaleFactorRoundingPolicy(Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
        app = QApplication(sys.argv[:1])
    return app


def _pump(app, rounds: int = 4) -> None:
    for _ in range(rounds):
        app.processEvents()


def _save_jpg(pixmap, out_path: Path, quality: int) -> Tuple[int, int, int]:
    """Save a QPixmap as a compressed JPG and return (width, height, bytes)."""
    out_path.parent.mkdir(parents=True, exist_ok=True)
    ok = pixmap.save(str(out_path), "JPG", quality)
    if not ok:
        raise RuntimeError(f"Failed to save JPG: {out_path}")
    return pixmap.width(), pixmap.height(), out_path.stat().st_size


def _composite_popup_over_window(window, popup, anchor_pos) -> Any:
    """Grab `window` and paint `popup` onto it at `anchor_pos` (window-local QPoint).

    Produces deterministic screenshots of open menus and dropdowns without
    relying on OS desktop screen capture.
    """
    from PySide6.QtGui import QPainter

    base = window.grab()
    popup.adjustSize()
    pop_pm = popup.grab()

    x = max(4, min(anchor_pos.x(), max(4, base.width() - pop_pm.width() - 4)))
    y = max(4, min(anchor_pos.y(), max(4, base.height() - pop_pm.height() - 4)))

    painter = QPainter(base)
    painter.drawPixmap(x, y, pop_pm)
    painter.end()
    return base


def _build_sample_videos() -> List[Any]:
    from rename_engine import VideoFile

    specs = [
        (
            "Fighter_2024_4K_HDR10Plus_clip01.mp4",
            "Fighter",
            "2024",
            "WEB-DL",
            ["Deepika Padukone"],
            "rooftop",
            {"resolution": "2160p", "media_format": "HDR10+", "duration": 252},
            "cr_1a2b3c4d5e",
        ),
        (
            "Gehraiyaan_1080p_SDR_scene.mp4",
            "Gehraiyaan",
            "2022",
            "BLURAY",
            ["Ananya Panday", "Deepika Padukone"],
            "beach",
            {"resolution": "1080p", "media_format": "SDR", "duration": 107},
            "cr_2b3c4d5e6f",
        ),
        (
            "Animal_2023_DoVi_scene03.mkv",
            "Animal",
            "2023",
            "AMZN",
            ["Rashmika Mandanna"],
            "rain",
            {"resolution": "2160p", "media_format": "DoVi", "duration": 194},
            "cr_3c4d5e6f7g",
        ),
        (
            "Gangubai_720p_HDTV_clip.mp4",
            "Gangubai Kathiawadi",
            "2022",
            "HDTV",
            ["Alia Bhatt"],
            "monologue",
            {"resolution": "720p", "media_format": "SDR", "duration": 79},
            "cr_4d5e6f7g8h",
        ),
        (
            "Kushi_2023_HDR10_clip.mp4",
            "Kushi",
            "2023",
            "JHS",
            ["Samantha Ruth Prabhu"],
            "dance",
            {"resolution": "1080p", "media_format": "HDR10", "duration": 213},
            "cr_5e6f7g8h9j",
        ),
    ]
    videos = []
    for fname, movie, year, source, cast, scene, media_info, clip_id in specs:
        v = VideoFile(f"/samples/{fname}")
        v.movie_name = movie
        v.year = year
        v.source = source
        v.cast = list(cast)
        v.scene_tag = scene
        v.media_info = dict(media_info)
        v.clip_id = clip_id
        videos.append(v)
    return videos


def _capture_theme(
    app,
    theme: str,
    out_dir: Path,
    quality: int,
    sections: set[str],
    window_size: Tuple[int, int],
) -> List[Dict[str, Any]]:
    from PySide6.QtCore import QPoint

    from design_system import ThemeManager
    from design_system.gallery import StyleGallery
    from rename_app import ClipRenamerApp
    from rename_engine import RenameOptions
    from ui.dialogs.about_dialog import AboutDialog
    from ui.dialogs.database_dialog import DatabaseManagerDialog
    from ui.dialogs.dry_run_dialog import RenamePlanDialog
    from ui.dialogs.history_dialog import RenameHistoryDialog
    from ui.dialogs.spotlight_palette import SpotlightSearchPalette
    from ui.dialogs.template_dialog import TemplateBuilderDialog
    from ui.dialogs.tmdb_token_dialog import TmdbTokenDialog

    records: List[Dict[str, Any]] = []
    theme_dir = out_dir / theme
    theme_dir.mkdir(parents=True, exist_ok=True)

    def record(slug: str, title: str, group: str, pixmap) -> None:
        out_path = theme_dir / f"{slug}.jpg"
        w, h, nbytes = _save_jpg(pixmap, out_path, quality)
        records.append(
            {
                "theme": theme,
                "slug": slug,
                "title": title,
                "group": group,
                "rel_path": f"{theme}/{slug}.jpg",
                "width": w,
                "height": h,
                "kb": round(nbytes / 1024, 1),
            }
        )
        print(f"  [{theme:5s}] {slug:34s} {w}x{h}  ({nbytes / 1024:6.1f} KB)")

    with tempfile.TemporaryDirectory(prefix=f"cr_shots_{theme}_", ignore_cleanup_errors=True) as tmp_dir:
        os.environ["CLIP_RENAMER_DATA_DIR"] = tmp_dir
        ThemeManager().apply(app, theme)

        win = ClipRenamerApp()
        win.set_theme(theme)
        win.resize(*window_size)
        win.show()
        _pump(app, 6)

        try:
            # --- 1. Main Window states ---
            if "main" in sections:
                record("01-main-empty", "Main window — Empty state", "main", win.grab())

            videos = _build_sample_videos()
            win.table_controller.add_videos(videos)
            win.refresh_all_previews()
            _pump(app, 6)

            if "main" in sections:
                win.select_no_files()
                _pump(app, 4)
                record("02-main-loaded", "Main window — Loaded clips", "main", win.grab())

                win.file_table.selectRow(0)
                _pump(app, 5)
                record("03-main-single-select", "Main window — Single selection & inspector", "main", win.grab())

                win.select_all_files()
                _pump(app, 5)
                record("04-main-bulk-select", "Main window — Bulk selection & inspector", "main", win.grab())

            # --- 2. Open menus, dropdowns & context menus ---
            if "menus" in sections:
                win.file_table.selectRow(0)
                _pump(app, 4)

                # Select dropdown menu
                select_menu = win.select_btn.menu()
                if select_menu is not None:
                    pos = win.select_btn.mapTo(win, QPoint(0, win.select_btn.height()))
                    record(
                        "05-menu-select-dropdown",
                        "Open dropdown — Select menu",
                        "menus",
                        _composite_popup_over_window(win, select_menu, pos),
                    )

                # Template preset dropdown menu
                preset_menu = win.preset_combo.menu()
                if preset_menu is not None:
                    pos = win.preset_combo.mapTo(win, QPoint(0, win.preset_combo.height()))
                    record(
                        "06-menu-template-dropdown",
                        "Open dropdown — Template presets",
                        "menus",
                        _composite_popup_over_window(win, preset_menu, pos),
                    )

                # Settings menu from native menubar
                settings_act = next(
                    (a for a in win.menuBar().actions() if a.text().replace("&", "") == "Settings"),
                    None,
                )
                if settings_act and settings_act.menu():
                    rect = win.menuBar().actionGeometry(settings_act)
                    pos = win.menuBar().mapTo(win, QPoint(rect.left(), rect.bottom()))
                    record(
                        "07-menu-settings",
                        "Open menu — Settings",
                        "menus",
                        _composite_popup_over_window(win, settings_act.menu(), pos),
                    )

                # Table column visibility menu
                if hasattr(win.table_controller, "_build_column_menu"):
                    col_menu = win.table_controller._build_column_menu()
                    pos = win.file_table.mapTo(win, QPoint(180, 28))
                    record(
                        "08-menu-table-columns",
                        "Open menu — Table column visibility",
                        "menus",
                        _composite_popup_over_window(win, col_menu, pos),
                    )

            # --- 3. Major Dialogs & Interactive Palettes ---
            if "dialogs" in sections:
                # Template Builder
                tpl_dlg = TemplateBuilderDialog(parent=win)
                tpl_dlg.resize(760, 520)
                tpl_dlg.show()
                _pump(app, 5)
                record("09-dialog-templates", "Dialog — Naming templates & presets", "dialogs", tpl_dlg.grab())
                tpl_dlg.close()

                # Dry-Run Rename Plan
                plan = win.rename_engine.plan_batch(videos, RenameOptions())
                plan_dlg = RenamePlanDialog(plan, parent=win)
                plan_dlg.resize(860, 520)
                plan_dlg.show()
                _pump(app, 5)
                record("10-dialog-dry-run", "Dialog — Dry-run rename plan", "dialogs", plan_dlg.grab())
                plan_dlg.close()

                # Rename History
                sample_history = [
                    {
                        "id": 1,
                        "timestamp": "2026-11-20 07:45:00",
                        "total_files": 5,
                        "is_undone": False,
                        "items": [
                            {
                                "id": 1,
                                "original_path": "/samples/Fighter_2024.mp4",
                                "new_path": "/samples/Fighter.2024.2160p.WEB-DL.HN1.rooftop.HDR10+.cr_1a2b3c4d5e.mp4",
                                "status": "applied",
                                "undo_state": "applied",
                            }
                        ],
                    }
                ]
                hist_dlg = RenameHistoryDialog(
                    history_data=sample_history,
                    undo_callback=lambda *_a: None,
                    reapply_callback=lambda *_a: None,
                    parent=win,
                )
                hist_dlg.resize(880, 560)
                hist_dlg.show()
                _pump(app, 5)
                record("11-dialog-history", "Dialog — Rename history", "dialogs", hist_dlg.grab())
                hist_dlg.close()

                # Database Manager (Clip Records, Cast Directory, Library Store)
                db_dlg = DatabaseManagerDialog(
                    clip_repo=win.clip_repo,
                    history_repo=win.history_repo,
                    activity_repo=win.activity_repo,
                    heroine_data=win.heroine_data,
                    library_path=getattr(win, "library_catalogue_path", None),
                    tmdb_cache=getattr(win, "tmdb_cache", None),
                    actress_repo=getattr(win, "actress_repo", None),
                    thread_pool=win.thread_pool,
                    rescan_callback=win._rescan_clip_paths,
                    instance_id=getattr(win, "gui_instance_id", None),
                    initial_tab=0,
                    parent=win,
                    plane=win._build_plane(),
                )
                db_dlg.resize(1120, 680)
                db_dlg.show()
                _pump(app, 5)
                for tab_idx, slug, title in [
                    (0, "12-dialog-db-clips", "Database Manager — Clip records"),
                    (1, "13-dialog-db-cast", "Database Manager — Cast directory"),
                    (2, "14-dialog-db-library", "Database Manager — Library connection"),
                ]:
                    if hasattr(db_dlg, "tabs"):
                        db_dlg.tabs.set_current_index(tab_idx)
                        _pump(app, 5)
                    record(slug, title, "dialogs", db_dlg.grab())
                db_dlg.close()

                # Spotlight / Quick Search Palette (Movies & Cast modes)
                sample_cast_data = {
                    "Deepika Padukone": {"code": "HN1", "aliases": ["dp"], "tmdb_id": 53975, "is_favorite": True},
                    "Alia Bhatt": {"code": "HN2", "aliases": ["ab"], "tmdb_id": 1108120, "is_favorite": True},
                    "Rashmika Mandanna": {"code": "HN3", "aliases": ["rm"], "tmdb_id": 1752056, "is_favorite": False},
                }
                spot = SpotlightSearchPalette(
                    parent=win,
                    heroine_data=sample_cast_data,
                    tmdb_cache=win.tmdb_cache,
                )
                spot.set_candidates(
                    [
                        {
                            "id": 784651,
                            "title": "Fighter",
                            "release_date": "2024-01-25",
                            "media_type": "movie",
                            "overview": "Top IAF aviators come together in the face of imminent danger.",
                            "vote_average": 7.1,
                        },
                        {
                            "id": 782838,
                            "title": "Animal",
                            "release_date": "2023-12-01",
                            "media_type": "movie",
                            "overview": "A hardened son's devotion to his father spirals into obsession.",
                            "vote_average": 6.8,
                        },
                    ]
                )
                spot.resize(780, 540)
                spot.show()
                _pump(app, 5)
                record("15-dialog-spotlight-movies", "Quick search — Movies mode", "dialogs", spot.grab())
                spot.set_palette_mode("actresses")
                _pump(app, 5)
                record("16-dialog-spotlight-cast", "Quick search — Cast directory mode", "dialogs", spot.grab())
                spot.close()

                # TMDB Token & About Dialogs
                tok_dlg = TmdbTokenDialog(parent=win)
                tok_dlg.show()
                _pump(app, 4)
                record("17-dialog-tmdb-settings", "Dialog — TMDB connection settings", "dialogs", tok_dlg.grab())
                tok_dlg.close()

                about_dlg = AboutDialog(parent=win, ffmpeg_available=True, ffprobe_available=True)
                about_dlg.show()
                _pump(app, 4)
                record("18-dialog-about", "Dialog — About Video Clip Renamer Pro", "dialogs", about_dlg.grab())
                about_dlg.close()

            # --- 4. Design System Style Gallery ---
            if "gallery" in sections:
                gal = StyleGallery()
                gal.apply_theme(theme)
                gal.resize(1160, 780)
                gal.show()
                _pump(app, 6)
                record("19-design-system-gallery", "Design System — Style gallery", "gallery", gal.grab())
                gal.close()

        finally:
            win.shutdown()
            for handle_attr in ("tmdb_client", "tmdb_cache", "db"):
                handle = getattr(win, handle_attr, None)
                if handle is not None and hasattr(handle, "close"):
                    try:
                        handle.close()
                    except Exception:
                        pass
            win.close()
            _pump(app, 4)
            gc.collect()

    return records


def _write_contact_sheet(out_dir: Path, all_records: List[Dict[str, Any]], quality: int) -> Path:
    """Generate a lightweight static HTML contact sheet for side-by-side Light/Dark review."""
    by_slug: Dict[str, Dict[str, Dict[str, Any]]] = {}
    order: List[str] = []
    for rec in all_records:
        slug = rec["slug"]
        if slug not in by_slug:
            by_slug[slug] = {}
            order.append(slug)
        by_slug[slug][rec["theme"]] = rec

    rows_html = []
    for slug in order:
        pair = by_slug[slug]
        first = next(iter(pair.values()))
        cards = []
        for theme in ("light", "dark"):
            if theme in pair:
                r = pair[theme]
                cards.append(
                    f'<figure class="shot {theme}">'
                    f'<a href="{html.escape(r["rel_path"])}" target="_blank">'
                    f'<img src="{html.escape(r["rel_path"])}" loading="lazy" alt="{html.escape(r["title"])} ({theme})">'
                    f"</a>"
                    f"<figcaption>{theme.title()} &middot; {r['width']}&times;{r['height']} &middot; {r['kb']} KB</figcaption>"
                    f"</figure>"
                )
        rows_html.append(
            f'<section class="row">'
            f"<h2>{html.escape(first['title'])} <span>{html.escape(slug)}</span></h2>"
            f'<div class="grid">{"".join(cards)}</div>'
            f"</section>"
        )

    total_kb = round(sum(r["kb"] for r in all_records), 1)
    doc = f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>Video Clip Renamer Pro — UI Screenshot Gallery</title>
<style>
  body {{ font-family: Inter, "Segoe UI", system-ui, sans-serif; margin: 24px; background: #f6f7f8; color: #202124; }}
  header {{ display: flex; justify-content: space-between; align-items: baseline; border-bottom: 1px solid #e6e8eb; padding-bottom: 12px; margin-bottom: 24px; }}
  header p {{ color: #5f6368; margin: 0; font-size: 13px; }}
  .row {{ margin-bottom: 32px; }}
  .row h2 {{ font-size: 16px; margin: 0 0 10px; }}
  .row h2 span {{ font-family: Consolas, monospace; font-size: 12px; color: #62676e; font-weight: 400; margin-left: 8px; }}
  .grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(460px, 1fr)); gap: 16px; }}
  figure.shot {{ margin: 0; background: #fff; border: 1px solid #e6e8eb; border-radius: 10px; overflow: hidden; }}
  figure.shot.dark {{ background: #202124; border-color: #34363a; color: #f1f3f4; }}
  figure.shot img {{ display: block; width: 100%; height: auto; }}
  figure.shot figcaption {{ padding: 8px 12px; font-size: 12px; color: #5f6368; }}
  figure.shot.dark figcaption {{ color: #b4b7bc; }}
</style>
</head>
<body>
<header>
  <h1>Video Clip Renamer Pro — UI Screenshots</h1>
  <p>{len(all_records)} JPGs &middot; Quality {quality} &middot; Total {total_kb} KB</p>
</header>
{"".join(rows_html)}
</body>
</html>
"""
    index_path = out_dir / "index.html"
    index_path.write_text(doc, encoding="utf-8")
    return index_path


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Capture Light & Dark JPG screenshots of all major Video Clip Renamer Pro UI states."
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=_REPO_ROOT / "screenshots",
        help="Destination folder for captured JPGs and index.html (default: ./screenshots).",
    )
    parser.add_argument(
        "--themes",
        nargs="+",
        choices=("light", "dark"),
        default=["light", "dark"],
        help="Themes to capture (default: light dark).",
    )
    parser.add_argument(
        "--quality",
        type=int,
        default=88,
        help="JPG compression quality 1-100 (default: 88 — crisp UI text, small file size).",
    )
    parser.add_argument(
        "--only",
        nargs="+",
        choices=("main", "menus", "dialogs", "gallery"),
        default=["main", "menus", "dialogs", "gallery"],
        help="Capture only selected UI groups (default: all).",
    )
    parser.add_argument("--width", type=int, default=1440, help="Main window width (default: 1440).")
    parser.add_argument("--height", type=int, default=900, help="Main window height (default: 900).")
    args = parser.parse_args(argv)

    quality = max(40, min(100, args.quality))
    app = _ensure_qt_app()

    all_records: List[Dict[str, Any]] = []
    for theme in args.themes:
        print(f"\nCapturing {theme} theme...")
        all_records.extend(
            _capture_theme(
                app=app,
                theme=theme,
                out_dir=args.output,
                quality=quality,
                sections=set(args.only),
                window_size=(args.width, args.height),
            )
        )

    index_path = _write_contact_sheet(args.output, all_records, quality)
    total_kb = round(sum(r["kb"] for r in all_records), 1)
    print(f"\nDone! Captured {len(all_records)} JPGs ({total_kb} KB total) in {args.output}")
    print(f"Open {index_path} in a browser for side-by-side Light/Dark inspection.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
