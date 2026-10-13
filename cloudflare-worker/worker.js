/**
 * Clip Renamer — Cloudflare Worker TMDB Edge Proxy & Accelerator
 *
 * Capabilities:
 *  1. Secret Token Storage: Uses `env.TMDB_TOKEN` (TMDB v4 Read Access Token Bearer).
 *     Clients don't need their own TMDB account/token.
 *  2. Search & Indian Cinema Boost:
 *     `GET /api/search?q=<query>&indian=<1|0>&female=<1|0>&page=<page>`
 *     - Multi-page candidate retrieval (pages 1-2)
 *     - Detects Indian languages (te, ta, hi, ml, kn, mr, bn, pa, gu, or, ur, as)
 *       and origin country 'IN'
 *     - Ranks Indian cinema actresses to top
 *     - Edge-cached on Cloudflare CDN (s-maxage=86400)
 *  3. Person Details:
 *     `GET /api/person/:id`
 *     - Fetches full profile with credits and place of birth
 *     - Edge-cached (s-maxage=604800)
 *  4. Portrait Image & Thumbnail Proxy:
 *     `GET /image/:size/*` or `GET /image/*` (defaults to /t/p/w185)
 *     - Proxies image.tmdb.org
 *     - Bypasses regional ISP DNS & RST blocks (Jio, Airtel, etc.)
 *     - Long-term CDN edge cached (30 days)
 *  5. Transparent API Proxy:
 *     `GET /proxy/*` -> mirrors `https://api.themoviedb.org/3/*` with Bearer auth
 *  6. Health Check:
 *     `GET /health` -> checks worker status and token configuration
 */

const TMDB_API_BASE = "https://api.themoviedb.org/3";
const TMDB_IMAGE_BASE = "https://image.tmdb.org/t/p";

const INDIAN_LANGUAGES = new Set([
  "hi", // Hindi / Bollywood
  "te", // Telugu / Tollywood
  "ta", // Tamil / Kollywood
  "ml", // Malayalam / Mollywood
  "kn", // Kannada / Sandalwood
  "mr", // Marathi
  "bn", // Bengali
  "pa", // Punjabi
  "gu", // Gujarati
  "or", // Odia
  "ur", // Urdu
  "as", // Assamese
]);

const CORS_HEADERS = {
  "Access-Control-Allow-Origin": "*",
  "Access-Control-Allow-Methods": "GET, POST, HEAD, OPTIONS",
  "Access-Control-Allow-Headers": "Content-Type, Authorization, X-Requested-With",
};

/**
 * Check if candidate person is connected to Indian cinema.
 */
function isIndianPerson(person) {
  if (!person) return false;

  const pob = (person.place_of_birth || "").toLowerCase();
  if (pob.includes("india")) return true;

  const kf = person.known_for || [];
  for (const item of kf) {
    if (!item) continue;
    const lang = (item.original_language || "").toLowerCase();
    if (INDIAN_LANGUAGES.has(lang)) return true;
    if (Array.isArray(item.origin_country) && item.origin_country.includes("IN")) {
      return true;
    }
  }

  return false;
}

/**
 * Standard JSON response helper with CORS and Edge cache control.
 */
function jsonResponse(data, status = 200, edgeTtlSeconds = 3600) {
  const cacheHeader =
    edgeTtlSeconds > 0
      ? `public, max-age=${Math.min(300, edgeTtlSeconds)}, s-maxage=${edgeTtlSeconds}`
      : "no-store, no-cache";

  return new Response(JSON.stringify(data), {
    status,
    headers: {
      "Content-Type": "application/json; charset=utf-8",
      "Cache-Control": cacheHeader,
      ...CORS_HEADERS,
    },
  });
}

/**
 * Fetch helper with Bearer authentication and Cloudflare cache tags.
 */
async function fetchTmdb(endpoint, params = {}, env, request) {
  // Use client token if passed, otherwise use Worker secret
  const authHeader = request.headers.get("Authorization");
  const token = authHeader ? authHeader.replace(/^Bearer\s+/i, "").trim() : env.TMDB_TOKEN;

  if (!token) {
    throw new Error(
      "No TMDB token configured. Set TMDB_TOKEN secret in Cloudflare or pass Authorization header."
    );
  }

  const url = new URL(`${TMDB_API_BASE}${endpoint}`);
  for (const [k, v] of Object.entries(params)) {
    if (v !== undefined && v !== null) {
      url.searchParams.set(k, String(v));
    }
  }

  return fetch(url.toString(), {
    headers: {
      Authorization: `Bearer ${token}`,
      Accept: "application/json",
      "User-Agent": "ClipRenamer-Cloudflare-Worker/1.0",
    },
    cf: {
      cacheTtl: 86400,
      cacheEverything: true,
    },
  });
}

export default {
  async fetch(request, env, ctx) {
    // Handle CORS preflight
    if (request.method === "OPTIONS") {
      return new Response(null, { headers: CORS_HEADERS });
    }

    const url = new URL(request.url);
    const pathname = url.pathname;

    try {
      // 1. Health check
      if (pathname === "/" || pathname === "/health") {
        const tokenConfigured = Boolean(env.TMDB_TOKEN);
        return jsonResponse(
          {
            status: "ok",
            service: "clip-renamer-tmdb-worker",
            version: "1.0.0",
            token_configured: tokenConfigured,
            message: tokenConfigured
              ? "TMDB Edge Proxy is fully operational."
              : "Warning: TMDB_TOKEN environment variable is not configured.",
          },
          200,
          0
        );
      }

      // 2. Search endpoint: /api/search?q=...&indian=1&female=1&page=1
      if (pathname === "/api/search") {
        const query = (url.searchParams.get("q") || url.searchParams.get("query") || "").trim();
        if (!query) {
          return jsonResponse({ error: "Missing required 'q' parameter." }, 400, 0);
        }

        const indianPref = url.searchParams.get("indian") !== "0";
        const femaleOnly = url.searchParams.get("female") !== "0";
        const pageReq = parseInt(url.searchParams.get("page") || "1", 10) || 1;

        // Fetch pages (if indian preference, scan up to 2 pages)
        const pagesToFetch = indianPref && pageReq === 1 ? [1, 2] : [pageReq];
        const pagePromises = pagesToFetch.map(async (pg) => {
          try {
            const res = await fetchTmdb("/search/person", { query, page: pg, include_adult: false }, env, request);
            if (!res.ok) return [];
            const data = await res.json();
            return data.results || [];
          } catch {
            return [];
          }
        });

        const pagesData = await Promise.all(pagePromises);
        const combined = pagesData.flat();

        // Deduplicate & format
        const seenIds = new Set();
        const results = [];

        for (const person of combined) {
          const tid = person.id;
          if (!tid || seenIds.has(tid)) continue;
          seenIds.add(tid);

          const gender = person.gender;
          if (femaleOnly && gender !== 1 && gender !== 0 && gender !== null) {
            continue;
          }

          const isInd = isIndianPerson(person);
          const knownTitles = (person.known_for || [])
            .map((item) => item.title || item.name)
            .filter(Boolean)
            .slice(0, 3)
            .join(", ");

          results.push({
            name: person.name || "",
            tmdb_id: tid,
            gender: gender,
            profile_path: person.profile_path || null,
            known_for: knownTitles,
            known_for_items: person.known_for || [],
            popularity: person.popularity || 0,
            is_indian: isInd,
            source: "tmdb_worker_search",
          });
        }

        // Rank results: Indian cinema first, then by popularity
        if (indianPref) {
          results.sort((a, b) => {
            if (a.is_indian && !b.is_indian) return -1;
            if (!a.is_indian && b.is_indian) return 1;
            return (b.popularity || 0) - (a.popularity || 0);
          });
        }

        return jsonResponse(
          {
            success: true,
            query,
            total_results: results.length,
            results,
          },
          200,
          86400 // Cache for 24h
        );
      }

      // 3. Person details: /api/person/:id
      const personMatch = pathname.match(/^\/api\/person\/(\d+)$/);
      if (personMatch) {
        const tmdbId = parseInt(personMatch[1], 10);
        const res = await fetchTmdb(`/person/${tmdbId}`, {}, env, request);
        if (!res.ok) {
          return jsonResponse({ error: `TMDB error (${res.status})` }, res.status, 0);
        }

        const details = await res.json();
        const isInd = isIndianPerson(details);

        const record = {
          name: details.name || "",
          tmdb_id: details.id || tmdbId,
          gender: details.gender,
          profile_path: details.profile_path,
          known_for: details.known_for_department || "",
          birthday: details.birthday || "",
          place_of_birth: details.place_of_birth || "",
          biography: details.biography || "",
          aliases: details.also_known_as || [],
          popularity: details.popularity || 0,
          is_indian: isInd,
          raw_details: details,
          source: "tmdb_worker_details",
        };

        return jsonResponse(record, 200, 604800); // Cache for 7 days
      }

      // 4. Image proxy: /image/:path or /image/w185/:path
      if (pathname.startsWith("/image/")) {
        let imageSubpath = pathname.substring("/image/".length);
        if (!imageSubpath) {
          return new Response("Missing image path", { status: 400 });
        }

        // Default to w185 if size prefix omitted
        if (!imageSubpath.startsWith("w") && !imageSubpath.startsWith("original")) {
          imageSubpath = `w185/${imageSubpath.replace(/^\/+/, "")}`;
        }

        const targetUrl = `${TMDB_IMAGE_BASE}/${imageSubpath}`;
        const imageRes = await fetch(targetUrl, {
          cf: {
            cacheTtl: 2592000, // 30 days
            cacheEverything: true,
          },
        });

        if (!imageRes.ok) {
          return new Response("Image not found", { status: imageRes.status });
        }

        const headers = new Headers(imageRes.headers);
        headers.set("Cache-Control", "public, max-age=604800, s-maxage=2592000, immutable");
        headers.set("Access-Control-Allow-Origin", "*");

        return new Response(imageRes.body, {
          status: 200,
          headers,
        });
      }

      // 5. Transparent TMDB API proxy: /proxy/* -> https://api.themoviedb.org/3/*
      if (pathname.startsWith("/proxy/")) {
        const subPath = pathname.substring("/proxy/".length);
        const params = Object.fromEntries(url.searchParams.entries());
        const proxyRes = await fetchTmdb(`/${subPath}`, params, env, request);

        const data = await proxyRes.json();
        return jsonResponse(data, proxyRes.status, 3600);
      }

      return jsonResponse({ error: "Endpoint not found" }, 404, 0);
    } catch (err) {
      return jsonResponse({ error: err.message || "Internal Worker Error" }, 500, 0);
    }
  },
};
