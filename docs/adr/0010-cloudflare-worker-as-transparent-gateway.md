# Cloudflare Worker as a transparent TMDB gateway

Status: accepted. Supersedes the smart-edge-routing parts of the original Worker integration.

The Cloudflare Worker started as a second business-logic tier: it merged search pages, filtered and ranked Indian-cinema candidates, and returned a worker-specific record shape (`tmdb_id`, string `known_for`, no `id`). The Python client already implements the same ranking, filtering, alias expansion, and pagination, but expected raw TMDB payloads. The two implementations drifted: person search dropped every Worker candidate, person imports failed on `person_from_details`, and movie search/credits returned 404 because the Worker never exposed the routes the client called.

We decided:

- **The Worker is a transparent 1:1 gateway.** `/proxy/<path>` mirrors `https://api.themoviedb.org/3/<path>`, `/image/<size>/<path>` mirrors `https://image.tmdb.org/t/p/<size>/<path>`, and `/health` reports status. The Worker injects `TMDB_TOKEN`, edge-caches, and streams responses; it does not parse, rank, filter, or rewrite payloads.
- **All TMDB business logic stays in `tmdb.py`.** Direct TMDB and the Worker are interchangeable adapters behind `TmdbClient`; callers never choose a transport.
- **The Worker owns credentials.** A configured Worker URL means the client never sends its local token through it. If the Worker reports no `TMDB_TOKEN` secret and a local token exists, the client falls back to direct TMDB.
- **Client-first migration.** The client switches to `/proxy/*` and `/image/*` first, which works against already-deployed Worker v1s. Worker v2 then deletes the smart `/api/*` routes and the duplicated ranking code. The only unsupported pair is old app + v2 Worker; the README documents "update the app first."
- **The gateway is GET/HEAD-only and has no CORS.** The desktop app does not need CORS, and the Worker URL is treated as the secret.
- **Both sides get contract tests.** Python tests exercise every `TmdbClient` operation through a fake gateway; Node tests exercise route mapping, token injection, cache TTLs, and error passthrough in `worker.js`.

## Consequences

- `/api/search` and `/api/person/:id` are retired in Worker v2. Existing Worker v1 deployments keep working with the current app because `/proxy/*` is already present.
- The Worker no longer duplicates Indian-cinema ranking or female filtering. A bug in that logic is fixed once, in `tmdb.py`.
- Person search, person details, movie/TV search, credits, and portraits now behave identically through either transport.
- A stale local token can no longer silently override the Worker secret.
- `cloudflare-worker/worker.test.js` runs in a separate CI job; the Worker remains a small, dependency-free module.
