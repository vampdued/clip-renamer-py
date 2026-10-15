# Controller-Driven Semantic Sorting and Flexible Column Visibility

Standard Qt table sorting (`QTableWidget.setSortingEnabled(True)`) performs lexicographical string comparisons on cell items. For technical video metadata, this produces erroneous ordering (e.g. resolution `480p` sorting after `2160p`, duration strings sorting chronologically out of order, and alphanumeric filenames sorting `Clip_10` before `Clip_2`). Crucially, raw Qt sorting rearranges rows independently of the canonical `video_files` domain model, causing desynchronization during batch execution.

We decided to implement 3-state typed semantic sorting within `ClipTableController`. The controller hooks header clicks, extracts domain-typed sort keys (numeric resolution pixel height, seconds of duration, integer year, and natural alphanumeric strings), sorts the underlying `VideoFile` list, and updates row indices synchronously. Clicking a column cycles from Ascending (▲) to Descending (▼) to original import order.

Additionally, we decided to make all metadata columns—including the destination `New Name` column—toggleable via a table header context menu (with only `Original` permanently locked), persisted in `settings.json`. This empowers users to declutter their workspace density, especially when utilizing the sidebar preview card.
