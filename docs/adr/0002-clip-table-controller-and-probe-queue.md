# ClipTableController Presentation Seam and Bounded MediaProbeQueue Concurrency

The main window (`rename_app.py`) historically held dual responsibilities: application-level coordination (menus, settings, theme, background threads) and low-level table state management (row creation, cell editing validation, selection counters, search filtering, and clipboard formatting). Furthermore, batch media probing spawned unbounded concurrent `ffprobe`/`ffmpeg` jobs without cooperative cancellation.

We decided to extract `ClipTableController` into `ui/controllers/clip_table_controller.py` to encapsulate all table row and cell lifecycle operations via Qt signals, while introducing `MediaProbeQueue` in `ui/controllers/probe_queue.py` with bounded worker concurrency (`max_workers = min(4, os.cpu_count() or 2)`) and targeted cancellation tokens.

This separation prevents process exhaustion during large directory imports, eliminates race conditions when users delete clips mid-probe, and shrinks `rename_app.py` into a focused high-level window coordinator while preserving full test backward compatibility via forwarding delegates.
