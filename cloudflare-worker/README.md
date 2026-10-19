# Clip Renamer — TMDB Cloudflare Worker Gateway

A transparent, 1:1 gateway in front of TMDB. The Worker injects your TMDB token,
proxies API and portrait requests through Cloudflare's edge, and caches the
results. It does **not** rank, filter, or reshape payloads — all TMDB business
logic stays in the desktop app.

### What it is for

1. **Secret token storage** — keep the TMDB Read Access Token in Cloudflare as
   the `TMDB_TOKEN` secret; desktop clients no longer need their own token.
2. **Bypass ISP blocks** — route `api.themoviedb.org` and `image.tmdb.org`
   through Cloudflare's edge, which avoids regional throttling/resets.
3. **Edge caching** — searches, person details, credits, and portraits are
   cached at the edge to reduce latency and TMDB API usage.
4. **No duplicated business logic** — Indian-cinema ranking, female filtering,
   alias expansion, and pagination are handled by `tmdb.py`, so the direct and
   Worker transports behave identically.

### Routes

| Route | Upstream |
|---|---|
| `GET /health` | Worker status (`contract_version`, `token_configured`) |
| `GET /proxy/<path>?<query>` | `https://api.themoviedb.org/3/<path>?<query>` |
| `GET /image/w185/<path>` | `https://image.tmdb.org/t/p/w185/<path>` |
| `GET /image/<path>` | `https://image.tmdb.org/t/p/w185/<path>` |
| `GET /image/original/<path>` | `https://image.tmdb.org/t/p/original/<path>` |

The Worker ignores any incoming `Authorization` header and always uses
`env.TMDB_TOKEN`. The URL is the only credential the desktop client needs.

---

## Deployment Option A: Cloudflare Dashboard (No CLI Required)

1. Log into your free [Cloudflare Dashboard](https://dash.cloudflare.com/).
2. In the left navigation, click **Compute (Workers & Pages)** → **Create** →
   **Create Worker**.
3. Name it `clip-renamer-tmdb-worker` (or any name you prefer) and click
   **Deploy**.
4. Click **Edit code**:
   - Replace the default code with the contents of [`worker.js`](worker.js).
   - Click **Deploy**.
5. Add your TMDB Secret Token:
   - Go to your Worker's **Settings** tab → **Variables and Secrets**.
   - Under **Secrets**, click **Add**.
   - Key: `TMDB_TOKEN`
   - Value: paste your TMDB v4 Read Access Token.
   - Click **Save and deploy**.
6. Copy your Worker URL (for example,
   `https://clip-renamer-tmdb-worker.<your-subdomain>.workers.dev`).

---

## Deployment Option B: Wrangler CLI

1. Ensure you have Node.js installed.
2. Open a terminal in this folder:
   ```bash
   cd cloudflare-worker
   ```
3. Authenticate with Cloudflare:
   ```bash
   npx wrangler login
   ```
4. Set your TMDB secret token:
   ```bash
   npx wrangler secret put TMDB_TOKEN
   ```
   *(Paste your TMDB v4 Read Access Token when prompted.)*
5. Deploy:
   ```bash
   npx wrangler deploy
   ```
6. Wrangler will print the live URL:
   `https://clip-renamer-tmdb-worker.<your-subdomain>.workers.dev`

---

## Configuring in Clip Renamer

1. Open **Settings → TMDB API Token…** (or the TMDB import dialog).
2. Paste your Worker URL into **Cloudflare Worker URL**.
3. Click **Check connection**. A green status confirms the gateway and the
   `TMDB_TOKEN` secret.
4. Click **Save settings**.

When a Worker URL is configured, the app uses the Worker for TMDB API calls and
portraits. The local Read Access Token is ignored for Worker requests; if the
Worker has no `TMDB_TOKEN` secret and a local token exists, the app falls back
to direct TMDB for that call.

### Upgrade order

This Worker v2 removes the old smart `/api/search` and `/api/person/:id` routes.
The desktop app switched to `/proxy/*` in the preceding release, so:

1. **Update Clip Renamer first.**
2. Then redeploy the Worker.

An old app talking to Worker v2 is unsupported. Worker v1 remains compatible
with the current app because it already exposes `/proxy/*`.

---

## Security notes

- The Worker URL is a bearer capability: anyone who has it can use your TMDB
  token. Do not publish it.
- CORS is deliberately not enabled. The desktop app does not need it.
- The Worker accepts only `GET` and `HEAD`.
- If you ever host a shared Worker for multiple users, put Cloudflare Access or
  rate limiting in front of it instead of sharing one URL.

---

## Tests

The gateway has no external test dependencies; it uses Node's built-in test
runner:

```bash
cd cloudflare-worker
node --test worker.test.js
```

The tests cover route mapping, token injection, the 405/404 paths, image URL
normalization, cache TTLs, and error passthrough.
