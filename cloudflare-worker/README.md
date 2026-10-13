# Clip Renamer — TMDB Cloudflare Worker

A lightweight, zero-maintenance Cloudflare Worker that acts as an edge proxy and accelerator for TMDB.

### Why use this Worker?
1. **Secret Token Storage**: Keep your TMDB Read Access Token inside Cloudflare Secrets (`TMDB_TOKEN`). Desktop clients don't need their own TMDB accounts.
2. **Bypass ISP Blocks**: In India and other regions, ISPs (Jio, Airtel) frequently throttle or reset connections to `api.themoviedb.org` and `image.tmdb.org`. This Worker proxies API requests and portraits through Cloudflare's global edge network.
3. **Global Edge Caching**: Search queries and portrait thumbnails are cached on Cloudflare's CDN, dramatically reducing network latency and TMDB API usage.
4. **Smart Regional Ranking**: Pre-filters and elevates Indian cinema actresses (`te`, `ta`, `hi`, `ml`, `kn`, etc.) directly on the server.

---

## Deployment Option A: Cloudflare Dashboard (No CLI Required)

1. Log into your free [Cloudflare Dashboard](https://dash.cloudflare.com/).
2. In the left navigation, click **Compute (Workers & Pages)** → **Create** → **Create Worker**.
3. Name it `clip-renamer-tmdb-worker` (or any name you prefer) and click **Deploy**.
4. Click **Edit code**:
   - Replace the default code with the contents of [`worker.js`](worker.js).
   - Click **Deploy** (top right).
5. Add your TMDB Secret Token:
   - Go to your Worker's **Settings** tab → **Variables and Secrets**.
   - Under **Secrets**, click **Add**.
   - Key: `TMDB_TOKEN`
   - Value: Paste your TMDB v4 Read Access Token.
   - Click **Save and deploy**.
6. Copy your Worker URL (e.g. `https://clip-renamer-tmdb-worker.<your-subdomain>.workers.dev`).

---

## Deployment Option B: Wrangler CLI

1. Ensure you have Node.js installed.
2. Open terminal in this folder:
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
   *(Paste your TMDB v4 Read Access Token when prompted)*
5. Deploy:
   ```bash
   npx wrangler deploy
   ```
6. Wrangler will print your live URL:
   `https://clip-renamer-tmdb-worker.<your-subdomain>.workers.dev`

---

## Configuring in Clip Renamer Desktop App

1. In Clip Renamer, open **Add Actresses from TMDB** (or **Settings**).
2. Click **TMDB API Token…**.
3. Paste your Worker URL into **Cloudflare Worker URL**:
   `https://clip-renamer-tmdb-worker.<your-subdomain>.workers.dev`
4. Click **Check connection**. Once verified with a green status, click **Save**.
5. Clip Renamer will now automatically route TMDB searches and portrait image downloads through your high-speed Cloudflare Worker!
