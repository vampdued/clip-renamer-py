# ADR-0019: Phase 6 scoping — deferred structural items

Date: 2026-10-23
Status: accepted (his "lets go with ur recomendations", 2026-10-23 20:27 IST)

## Context

Plan A "Surgical" Phases 0–5 are complete and committed, plus the safe
headless half of Phase 6 (F-014 typed ControlPlane, F-106 required clip_repo).
The remaining Phase 6 items are structural or design-level. Each was put to
him as an MCQ with a recommendation; he accepted all recommendations.

## Decisions

- **F-054 (GUI coordinator extraction, ~700 lines): DEFERRED** to a fresh
  session with GUI-diff review. Highest-risk change in the plan; headless
  tests cannot verify Qt signal wiring; a mistake surfaces on his Windows
  machine. Not a night-before-placement-test job.
- **F-059 (movie search-flow reroute): DEFERRED / KEPT AS-IS.** F-060 already
  eliminated the double-write on the popup-pick gesture (the actual bug).
  Rerouting cache-hit/single-result auto-apply through the panel is a UX and
  plumbing change, not a surgical fix.
- **F-037 (probe default inspector): KEPT AS-IS.** The control plane already
  passes its configured inspector; the fresh-inspector default only serves
  standalone/test construction.
- **F-064 / F-071 / F-072 (dialog migration, DI uniformity, dirty-check
  redesign): DEFERRED.** Real design refactors, not surgical fixes.
- **F-108 (split ClipRecorder.record, ~130 lines): DEFERRED** to a focused
  session. Critical record-projection path; a subtle mistake corrupts data.
- **F-013 (rename user-facing `batch_id` → `target_id`): KEPT AS-IS.** The
  name is imprecise (it can address data-edit IDs) but the MCP/CLI contract
  stability matters more; renaming breaks existing agent scripts.
- **F-044 (delete `:title` / `:clean` template modifiers): KEPT.** Deleting
  them silently alters user-saved custom presets (`apply_modifier` falls
  through to the unmodified value).

## Consequences

- Plan A execution is complete for all surgical items. The deferred items
  above are recorded here, not lost — each names its trigger for revisit
  (F-054: review session; F-059/F-037: design decision; F-108: focused
  session; F-013/F-044: only if he asks).
- No code changes in this ADR. The work tree stands at 9 commits on local
  `main`, full suite 914 passed (1 pre-existing env failure).
