# Typo-tolerant person search

## Context

TMDB's `/search/person` endpoint has no fuzzy-match parameter. A misspelled but recognizable name such as `pooja hedge` therefore returns nothing, or returns a different person who shares a first name. The client already has two useful local sources — the SQLite TMDB cache and the actress codebook — plus the `difflib` convention used by `actress_resolver.py`.

The Worker is deliberately a transparent 1:1 gateway, so typo handling cannot live there. It must remain in `tmdb.py`.

## Decision

- **The literal query runs first, once.** A credible match is defined by a composite score of whole-string and per-token `SequenceMatcher` similarity: exact/prefix names are always credible; otherwise `score >= 0.80`.
- **Only a weak literal result spends fallback requests.** Up to two extra searches are made, in this order:
  1. cached/codebook canonical names that look like the typo (`>= 0.75` composite score);
  2. distinctive query tokens, surname first and first name second.
- **Results are annotated, never auto-selected.** Recovered candidates carry `match_kind = "close"` and are ranked first by match score. The live typeahead appends `· close match`; the import card shows a `Close match` badge. Candidates below the `_PERSON_MATCH_FLOOR` (0.65) are filtered out unless a strong match exists.
- **Unknown-gender candidates are adaptive.** In heroine mode they are included only when fewer than three explicit female results exist; explicit male/non-binary results are still excluded.
- **Credential and configuration errors are never swallowed.** `TmdbAuthError` and `TmdbWorkerConfigError` propagate through the search/lookup seam so the GUI's Worker-only setup fails visibly and actionably.
- **Transient transport errors get one bounded retry.** `429`/`502`/`503`/`504` are retried once with a capped `Retry-After` delay; `401` and `404` are not. Worker-missing-secret `503`s are treated as configuration errors and are not retried.

## Consequences

- Live typeahead can make at most three person-search requests for a weak query; import/lookup paths use the same budget per literal query.
- A worker-only configuration (`has_token()` true, local keyring token absent) participates in all search/import flows without pretending a local token is required.
- Search order is explicit and testable; a wrong but plausible name remains visible below the recovered candidate instead of being silently discarded.
- All ranking and correction remains in the headless `tmdb.py` client; the Worker stays transparent.
