# TMDB Movie Enrichment and Interactive Cast Bridge Chips

Automated movie scrapers and full-metadata fetchers assume video files represent entire films, blindly assigning all cast members to the destination file. In Clip Renamer Pro, media assets represent trimmed sequence clips (individual scenes, songs, or dialogue sequences). Overwriting clip metadata with every actress in the movie causes incorrect filenames and heavy editing friction.

We decided to implement an On-Demand **Movie Enrichment & Cast Bridge** architecture:
1. **Explicit On-Demand Sync**: The `Movie/Series` field in `ClipInspectorPanel` features an on-demand `[🔍 TMDB]` button and an `Enter` keyboard trigger. It never interrupts free typing or throws empty warnings for unlisted/adult clips.
2. **Interactive Cast Chips**: Upon matching a movie or web series, the movie's female cast members (`gender: 1`, ordered by billing) are surfaced as clickable **Quick-Add Cast Chips** below the `Heroines` input. The user clicks a chip to toggle the specific actress appearing in that exact scene, preserving granular per-clip precision.
3. **Decoupled Bulk Sync**: When multiple clips are selected in the main table, syncing a movie updates the canonical `movie_name` and `year` across all selected rows simultaneously, while keeping actress and scene tag assignments independent per clip.
4. **Offline SQLite Caching**: Matched movie records, TMDB IDs, poster paths, and cast arrays are cached in `tmdb_cache.db` (`movies` table) so repeated clips from the same movie sync instantly with zero network delay and full offline support.
5. **Direct TMDB Web Link**: A subtle `[TMDB ↗]` badge appears beside the movie title when matched, enabling one-click browser inspection of official posters, trivia, and scene context.
