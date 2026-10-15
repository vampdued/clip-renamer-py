# Hybrid Storage Architecture: Atomic JSON for Configuration and SQLite for Relational Entities

Clip Renamer stores client application settings and template presets in `settings.json` managed via `SettingsStore`, while actresses, aliases, and batch rename history are stored in `clip_renamer.db` managed via `AppDatabase`.

We decided to keep this storage boundary rather than unifying all settings into a SQLite key-value table. Atomic JSON (`.tmp` write followed by atomic rename) guarantees that configuration remains human-readable, portable, and immune to SQLite database locks or corruption during background media processing, while SQLite remains dedicated to transactional, relational entity queries.
