# Source tag vocabulary — one canonical token, enforced in the domain model

Status: accepted.

A clip's Source tag had no definition. `VideoFile.source` was a free string, the inspector's
placeholder said `WEB-DL`, the template token hint and the CLI help said `NF`/`AMZN`, and the two
renderers disagreed about emptiness: the template path drops an empty `{source}` while the legacy
formatter substitutes a literal `SRC`. Nothing validated the field, so `webdl`, `WEB.DL` and
`WEB-DL` produced three different filenames for the same release.

We decided:

- **One vocabulary module, `source_tags.py`** — headless, no Qt, no I/O, no state. It owns the
  Platform tokens (Indian platforms first: `JHS`, `ZEE5`, `SLIV`, `JC`, `MX`, `SUNNXT`, then
  `AMZN`, `NF`, `DSNP`, `ATVP`), the release Standards (`WEB-DL`, `WEBRip`, `HDRip`, `BluRay`,
  `BDREMUX`, `DVDRip`, `PreDVD`, `HDCAM`, `DVDScr`, `HDTV`), and the alias map between spellings.
- **Enforcement lives in `VideoFile.source`, not in callers.** It is a property whose setter calls
  `normalize_source`, so the GUI commit, plan-JSON restore, project load, CLI `--source` and MCP
  `plan(source=…)` are all canonical without knowing the vocabulary exists. Normalising at each
  input boundary was rejected: that is a rule six call sites must remember, not an invariant.
- **Nothing is rejected.** A known alias becomes its canonical token (`webdl`, `bd.remux`,
  `jiohotstar` → `WEB-DL`, `BDREMUX`, `JHS`); anything else is trimmed and upper-cased and kept, so
  free text remains legal and no value is lost. Ultra-short aliases (`hs`, `cam`, `scr`, `z5`) are
  deliberately absent because an alias silently rewrites what the user typed.
- **Canonical tokens are dot-free.** A dot is the template separator, so a dotted token would leak
  `..` into filenames. Case follows scene convention rather than a rule: `WEB-DL` and `BDREMUX` are
  caps, `WEBRip` / `HDRip` / `BluRay` / `DVDScr` keep their familiar spelling.
- **The inspector offers a pick-list, not an enum.** An arrow button opens a grouped menu —
  Platforms, Standards, and *In this project* (tags already on the selection, deduped, capped) —
  rebuilt on every open. Picking a tag only fills the field; Apply stays the single place that
  mutates clips, so bulk mode replaces the `Mixed` placeholder through the same path as typing.
  Nothing is auto-filled: an invented source is a silent wrong rename.
- **The table cell stays free text.** It canonicalises through the same property and the cell is
  refreshed to the canonical token; it gets no dropdown. One surface first.
- **No migration and no render-time rewriting.** Existing Clip Records and project files keep their
  bytes until the next explicit save; the template path and the legacy `SRC` fallback are untouched.

## Consequences

- Legacy values (`"webdl"` in an old `.crproj` or Clip Record) are canonical **in memory** as soon as
  they enter a `VideoFile`, and are written back canonical on the next save. No rewrite on open, no
  migration, and no false dirty flag — `ProjectSession.mark_dirty` is event-driven, not snapshot-diffed.
- `None` from a hand-edited plan JSON is coerced to `""` instead of reaching `str.upper()`.
- Unknown values are upper-cased, which is visible but harmless: the field still accepts them.
- The legacy formatter's `SRC` fallback still disagrees with the template path about empty sources.
  That is a separate decision about the legacy renderer, recorded here rather than fixed silently.
- CLI help and `docs/mcp-usage-guide.md` now teach the vocabulary; there is no `sources` listing tool
  or subcommand, so agents learn it from documentation and the canonical plan output.
