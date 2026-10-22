# Data Directory, Portable Mode, and the Clip Record publication contract

Status: accepted — superseded in part by ADR-0012 (Clip ID as durable identity): the path-identity clause is retired; the Data Directory and Portable Mode decisions stand.

Every durable artefact the application owns is currently resolved relative to the launch directory — `clip_renamer.db`, `tmdb_cache.db`, `heroine_codes.json`, `settings.json`, `app.log`, and `.thumbnails/`. Where a user's data lands therefore depends on where the executable happened to be started from, which happens to make the app feel portable but makes the data undiscoverable to anything but the app itself. At the same time an external consumer — a media server — needs each clip's resolved identity as structured data, and that identity does not exist anywhere on disk: `rename_items` records the move plus technical facts (`status`, `file_size`, `duration`, `resolution`, `media_format`) and drops the movie, the year, the TMDB ids, the cast, and the scene tag. After a rename the only durable link from a clip to its movie and actresses is the filename it produced.

We decided that a single **Data Directory** resolver owns every path in the application, and that no component resolves a path relative to the working directory. The location is chosen by the first of these to match: `--data-dir <path>`, then `CLIP_RENAMER_DATA_DIR`, then a marker file beside the executable, then the per-user default (`%APPDATA%\ClipRenamer\` on Windows). The marker file is the **Portable Mode** switch, so portability stays something a user can see and create by hand; a one-time migration moves the existing relative artefacts into the resolved directory.

Credentials are deliberately **excluded** from the Data Directory. The TMDB Read Access Token stays in the OS keyring (`tmdb.py`: service `clip-renamer`, account `tmdb`, "never in files"). A portable folder therefore carries library data but not access to the network, and re-authenticates once per machine. A read access token in plaintext beside library data on removable media is the worst available storage location, and it is not worth trading the invariant for a single re-entry.

We decided that the clip's resolved identity becomes durable as a **Clip Record**: the current-state projection of one clip, replaced in place as the clip is re-resolved. SQLite remains authoritative, and `clip_library.json` is written beside it as the readable publication contract — carrying `schema_version`, `generated_at`, `clips[]`, and `actresses{}` — so a consumer that cannot speak SQLite can be pointed at one file. The existing batch/item tables remain the rename *event* log, which answers "what did I do at 14:02?" and continues to back undo; it is not the consumer contract.

## Consequences

- The Clip Record is a deliberate projection, not a copy of the Clip. Three projection decisions are load-bearing:
  - Identity is the normalised current path, with `original_path` retained; a synthetic clip id would need rename-tracking that does not exist, and a content hash would mean reading every file.
  - Cast is inlined per member as `{code, tmdb_person_id, name}` so the JSON is flat and displayable without a join, while the heavy identity fields (biography, birthday, photos, tags) stay once in `actresses{}` keyed by code.
  - The Movie's poster and full cast are **not** copied into the record. They belong to the Movie Enrichment cache and are referenced by `tmdb_movie_id`; a clip's cast assignment is never inferred wholesale from its movie's cast.
- A clip that moves outside the application is not deleted from the contract. `last_seen_at` lets a consumer read it as a **Stale Clip Record** instead of having the library silently shrink.
- A portable Data Directory does not carry credentials; this is the intended behaviour, not a defect to be fixed later.
- Consumers couple to `schema_version`; changing the record's shape means incrementing it, and the internal rename event log's shape can change without a contract bump.
- The retired relative paths leave no fallback: after migration, a stale `clip_renamer.db` in an old working directory is ignored rather than silently adopted.
