#!/usr/bin/env python3
"""Capture Studio Light and Studio Dark UI screenshots of Clip Renamer v2.0.

Boots ClipRenamerCore + MainWindow inside an isolated temporary Data Directory
(never touching real user databases or media files), captures MainWindow,
LibraryDialog (both tabs), HistoryDialog, TemplateDialog, McpSetupDialog,
DryRunDialog, TmdbTokenDialog, AboutDialog, and StyleGallery in both themes,
and writes `<output>/index.html`.

Usage:
    uv run python tools/capture_ui_screenshots.py
    uv run python tools/capture_ui_screenshots.py --themes light dark --only main dialogs gallery
"""

from __future__ import annotations

import argparse
import gc
import html
import os
import sys
import tempfile
from pathlib import Path
from typing import Any, Literal

_SCRIPT_DIR = Path(__file__).resolve().parent
_REPO_ROOT = _SCRIPT_DIR.parent if _SCRIPT_DIR.name == "tools" else _SCRIPT_DIR
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))


def _ensure_qt_app() -> Any:
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance()
    if app is None:
        QApplication.setHighDpiScaleFactorRoundingPolicy(Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
        app = QApplication(sys.argv[:1])
    return app


def _pump(app: Any, rounds: int = 4) -> None:
    for _ in range(rounds):
        app.processEvents()


def _save_jpg(pixmap: Any, out_path: Path, quality: int) -> tuple[int, int, int]:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    ok = pixmap.save(str(out_path), "JPG", quality)
    if not ok:
        raise RuntimeError(f"Failed to save JPG: {out_path}")
    return pixmap.width(), pixmap.height(), out_path.stat().st_size


def _seed_sample_workspace(core: Any, media_dir: Path) -> None:
    from clip_renamer.core.media import MediaProbeResult
    from clip_renamer.domain.clip import ClipEdit

    samples = [
        (
            "Fighter_2024_4K_HDR10Plus_clip01.mp4",
            "Fighter",
            2024,
            "NF",
            "WEB-DL",
            ("Deepika Padukone",),
            "rooftop",
            "2160p",
            "HDR10+",
            252.0,
        ),
        (
            "Gehraiyaan_1080p_SDR_scene.mp4",
            "Gehraiyaan",
            2022,
            "AMZN",
            "BluRay",
            ("Ananya Panday", "Deepika Padukone"),
            "beach",
            "1080p",
            "SDR",
            107.0,
        ),
        (
            "Animal_2023_DoVi_scene03.mkv",
            "Animal",
            2023,
            "AMZN",
            "WEB-DL",
            ("Rashmika Mandanna",),
            "rain",
            "2160p",
            "DOVI",
            194.0,
        ),
        (
            "Kushi_2023_HDR10_clip.mp4",
            "Kushi",
            2023,
            "JHS",
            "WEBRip",
            ("Samantha Ruth Prabhu",),
            "dance",
            "1080p",
            "HDR10",
            213.0,
        ),
    ]

    media_dir.mkdir(parents=True, exist_ok=True)
    paths: list[str] = []
    for fname, *_rest in samples:
        p = media_dir / fname
        p.write_bytes(b"demo-video-bytes")
        paths.append(str(p))

    staged = core.store.stage_files(paths, actor="gui")
    edits: dict[str, ClipEdit] = {}
    probes: list[MediaProbeResult] = []
    for clip, (fname, movie, year, platform, standard, cast, scene, res, fmt, dur) in zip(staged, samples, strict=True):
        edits[clip.clip_id] = ClipEdit(
            movie_title=movie,
            year=year,
            platform=platform,
            standard=standard,
            cast=cast,
            scene_tag=scene,
        )
        probes.append(
            MediaProbeResult(
                filepath=str(media_dir / fname),
                resolution=res,
                media_format=fmt,
                duration_sec=dur,
            )
        )
    core.store.edit_clips(edits, actor="gui", summary="Seed sample metadata")
    core.store.apply_probe_results(probes)


def _capture_theme(
    app: Any,
    theme: Literal["light", "dark"],
    out_dir: Path,
    quality: int,
    sections: set[str],
    window_size: tuple[int, int],
) -> list[dict[str, Any]]:
    from clip_renamer.core.facade import ClipRenamerCore
    from clip_renamer.design_system import ThemeManager
    from clip_renamer.storage.data_dir import DataDirectory
    from clip_renamer.ui.dialogs import (
        AboutDialog,
        DryRunDialog,
        HistoryDialog,
        LibraryDialog,
        McpSetupDialog,
        TemplateDialog,
        TmdbTokenDialog,
    )
    from clip_renamer.ui.main_window import MainWindow
    from tools.style_gallery import StyleGallery

    records: list[dict[str, Any]] = []
    theme_dir = out_dir / theme
    theme_dir.mkdir(parents=True, exist_ok=True)

    def record(slug: str, title: str, group: str, pixmap: Any) -> None:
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

    with tempfile.TemporaryDirectory(prefix=f"cr_v2_shots_{theme}_", ignore_cleanup_errors=True) as tmp_dir:
        tmp_path = Path(tmp_dir)
        data_root = tmp_path / "data"
        os.environ["CLIP_RENAMER_DATA_DIR"] = str(data_root)

        ThemeManager().apply(app, theme)
        core = ClipRenamerCore(data_dir=DataDirectory(data_root), seed_if_empty=True)
        core.config.theme = theme
        win = MainWindow(core)
        win.resize(*window_size)
        win.show()
        _pump(app, 6)

        try:
            if "main" in sections:
                record("01-main-empty", "Main window — Empty state", "main", win.grab())

            _seed_sample_workspace(core, tmp_path / "samples")
            _pump(app, 6)

            if "main" in sections:
                win.table_view.clearSelection()
                _pump(app, 4)
                record("02-main-loaded", "Main window — Loaded clips", "main", win.grab())

                win.table_view.selectRow(0)
                _pump(app, 5)
                record("03-main-single-select", "Main window — Single selection & inspector", "main", win.grab())

                win.table_view.selectAll()
                _pump(app, 5)
                record("04-main-bulk-select", "Main window — Bulk selection & inspector", "main", win.grab())

            if "dialogs" in sections:
                lib_dlg = LibraryDialog(core, win)
                lib_dlg.show()
                lib_dlg.tabs.setCurrentIndex(0)
                _pump(app, 5)
                record("05-dialog-library-clips", "LibraryDialog — Clips tab", "dialogs", lib_dlg.grab())
                lib_dlg.tabs.setCurrentIndex(1)
                _pump(app, 5)
                record("06-dialog-library-cast", "LibraryDialog — Cast & TMDB tab", "dialogs", lib_dlg.grab())
                lib_dlg.close()

                hist_dlg = HistoryDialog(core, win)
                hist_dlg.resize(840, 480)
                hist_dlg.show()
                _pump(app, 5)
                record("07-dialog-history", "HistoryDialog — CommandJournal", "dialogs", hist_dlg.grab())
                hist_dlg.close()

                tpl_dlg = TemplateDialog(core, win)
                tpl_dlg.show()
                _pump(app, 4)
                record("08-dialog-template", "TemplateDialog — Naming template", "dialogs", tpl_dlg.grab())
                tpl_dlg.close()

                plan = core.store.plan_rename(check_disk=True)
                dry_dlg = DryRunDialog(plan, win)
                dry_dlg.show()
                _pump(app, 4)
                record("09-dialog-dry-run", "DryRunDialog — Rename plan", "dialogs", dry_dlg.grab())
                dry_dlg.close()

                mcp_dlg = McpSetupDialog(core, win)
                mcp_dlg.show()
                _pump(app, 4)
                record("10-dialog-mcp-setup", "McpSetupDialog — Local AI / MCP setup", "dialogs", mcp_dlg.grab())
                mcp_dlg.close()

                tok_dlg = TmdbTokenDialog(core, win)
                tok_dlg.show()
                _pump(app, 4)
                record("11-dialog-tmdb-token", "TmdbTokenDialog — Credentials", "dialogs", tok_dlg.grab())
                tok_dlg.close()

                about_dlg = AboutDialog(win)
                about_dlg.show()
                _pump(app, 4)
                record("12-dialog-about", "AboutDialog — Clip Renamer v2", "dialogs", about_dlg.grab())
                about_dlg.close()

            if "gallery" in sections:
                gal = StyleGallery()
                gal.apply_theme(theme)
                gal.resize(1160, 780)
                gal.show()
                _pump(app, 6)
                record("13-design-system-gallery", "StyleGallery — Design system tokens", "gallery", gal.grab())
                gal.close()
        finally:
            win.shutdown()
            win.close()
            core.close()
            _pump(app, 4)
            gc.collect()

    return records


def _write_contact_sheet(out_dir: Path, all_records: list[dict[str, Any]], quality: int) -> Path:
    by_slug: dict[str, dict[str, dict[str, Any]]] = {}
    order: list[str] = []
    for rec in all_records:
        slug = rec["slug"]
        if slug not in by_slug:
            by_slug[slug] = {}
            order.append(slug)
        by_slug[slug][rec["theme"]] = rec

    rows_html: list[str] = []
    for slug in order:
        pair = by_slug[slug]
        first = next(iter(pair.values()))
        cards: list[str] = []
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
<title>Clip Renamer v2.0 — UI Screenshot Gallery</title>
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
  <h1>Clip Renamer v2.0 — UI Screenshots</h1>
  <p>{len(all_records)} JPGs &middot; Quality {quality} &middot; Total {total_kb} KB</p>
</header>
{"".join(rows_html)}
</body>
</html>
"""
    index_path = out_dir / "index.html"
    index_path.write_text(doc, encoding="utf-8")
    return index_path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Capture Light & Dark JPG screenshots of Clip Renamer v2.0.")
    parser.add_argument("--output", type=Path, default=_REPO_ROOT / "screenshots", help="Destination folder.")
    parser.add_argument("--themes", nargs="+", choices=("light", "dark"), default=["light", "dark"])
    parser.add_argument("--quality", type=int, default=88)
    parser.add_argument(
        "--only", nargs="+", choices=("main", "dialogs", "gallery"), default=["main", "dialogs", "gallery"]
    )
    parser.add_argument("--width", type=int, default=1380)
    parser.add_argument("--height", type=int, default=840)
    args = parser.parse_args(argv)

    quality = max(40, min(100, args.quality))
    app = _ensure_qt_app()

    all_records: list[dict[str, Any]] = []
    for theme in args.themes:
        theme_lit: Literal["light", "dark"] = "dark" if theme == "dark" else "light"
        print(f"\nCapturing {theme_lit} theme...")
        all_records.extend(
            _capture_theme(
                app=app,
                theme=theme_lit,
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
