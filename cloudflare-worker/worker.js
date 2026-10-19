/**
 * Clip Renamer — Cloudflare Worker TMDB Gateway
 *
 * A transparent, 1:1 gateway in front of TMDB. It does not rank, filter, or
 * reshape payloads; all business logic lives in the desktop client.
 *
 * Routes:
 *   GET /health                 -> gateway status + contract version
 *   GET /proxy/<tmdb path>      -> https://api.themoviedb.org/3/<tmdb path>
 *   GET /image/<size>/<path>    -> https://image.tmdb.org/t/p/<size>/<path>
 *   GET /image/<path>           -> defaults to w185
 *
 * The Worker owns the TMDB credential (`TMDB_TOKEN`). Incoming Authorization
 * headers are deliberately ignored so a stale local token can never override
 * the Worker secret. Responses are streamed through unchanged.
 */

const TMDB_API_BASE = "https://api.themoviedb.org/3";
const TMDB_IMAGE_BASE = "https://image.tmdb.org/t/p";
const CONTRACT_VERSION = 2;
const SERVICE_NAME = "clip-renamer-tmdb-worker";
const USER_AGENT = "ClipRenamer-Cloudflare-Worker/2.0";

const JSON_HEADERS = {
  "Content-Type": "application/json; charset=utf-8",
  "Cache-Control": "no-store",
};

function jsonResponse(data, status = 200) {
  return new Response(JSON.stringify(data), {
    status,
    headers: JSON_HEADERS,
  });
}

function healthPayload(env) {
  const tokenConfigured = Boolean(env.TMDB_TOKEN);
  return {
    status: "ok",
    service: SERVICE_NAME,
    version: "2.0.0",
    contract_version: CONTRACT_VERSION,
    token_configured: tokenConfigured,
    message: tokenConfigured
      ? "TMDB gateway is fully operational."
      : "Warning: TMDB_TOKEN environment variable is not configured.",
  };
}

/**
 * Edge-cache TTL for a /proxy/* path. Caching is transport-level; the payload
 * is never modified.
 */
export function cacheTtlForApiPath(pathname) {
  if (pathname.startsWith("/proxy/search/")) return 86400; // 24 hours
  if (/^\/proxy\/person\/\d+$/.test(pathname)) return 604800; // 7 days
  if (/^\/proxy\/(movie|tv)\/\d+\/credits$/.test(pathname)) return 3600; // 1 hour
  return 3600;
}

/**
 * Build the upstream image URL. A missing size prefix defaults to w185; a
 * path whose first segment is not a valid TMDB size is treated as a path, not
 * as a size (so `/image/wxyz.jpg` does not become `/t/p/wxyz.jpg`).
 */
export function buildImageUrl(pathname) {
  const raw = pathname.slice("/image/".length);
  if (!raw) return null;
  const [first, ...rest] = raw.split("/");
  if (/^(w\d+|original)$/.test(first) && rest.length > 0) {
    return `${TMDB_IMAGE_BASE}/${raw}`;
  }
  return `${TMDB_IMAGE_BASE}/w185/${raw}`;
}

function cacheControlFor(status, ttl) {
  if (status === 200 && ttl > 0) {
    return `public, max-age=300, s-maxage=${ttl}`;
  }
  return "no-store";
}

function statusCacheRules(ttl) {
  // Cache successful reads only; never cache redirects, client errors, or
  // upstream failures. The desktop client treats every non-200 as an error.
  return {
    "200": ttl,
    "201-299": 0,
    "300-399": 0,
    "400-499": 0,
    "500-599": 0,
  };
}

function copyHeaders(upstream, names) {
  const headers = new Headers();
  for (const name of names) {
    const value = upstream.headers.get(name);
    if (value) headers.set(name, value);
  }
  return headers;
}

async function proxyApi(request, env, pathname, searchParams, fetchImpl) {
  if (!env.TMDB_TOKEN) {
    return jsonResponse({ error: "TMDB_TOKEN secret is not configured in Cloudflare." }, 503);
  }

  const subPath = pathname.slice("/proxy/".length);
  const target = new URL(`${TMDB_API_BASE}/${subPath}`);

  // Reject path traversal that would escape TMDB's /3 API root.
  if (!target.pathname.startsWith("/3/")) {
    return jsonResponse({ error: "Invalid TMDB API path." }, 400);
  }

  for (const [key, value] of searchParams.entries()) {
    target.searchParams.append(key, value);
  }

  const ttl = cacheTtlForApiPath(pathname);
  const upstream = await fetchImpl(target.toString(), {
    method: request.method,
    headers: {
      Authorization: `Bearer ${env.TMDB_TOKEN}`,
      Accept: "application/json",
      "User-Agent": USER_AGENT,
    },
    cf: {
      cacheEverything: true,
      cacheTtl: ttl,
      cacheTtlByStatus: statusCacheRules(ttl),
    },
  });

  const headers = copyHeaders(upstream, ["Content-Type", "ETag"]);
  headers.set("Cache-Control", cacheControlFor(upstream.status, ttl));
  const body =
    request.method === "HEAD" || upstream.status === 204 || upstream.status === 304
      ? null
      : upstream.body;

  return new Response(body, { status: upstream.status, headers });
}

async function proxyImage(request, pathname, fetchImpl) {
  const targetUrl = buildImageUrl(pathname);
  if (!targetUrl) {
    return jsonResponse({ error: "Missing image path." }, 400);
  }

  const target = new URL(targetUrl);
  if (!target.pathname.startsWith("/t/p/")) {
    return jsonResponse({ error: "Invalid image path." }, 400);
  }

  const upstream = await fetchImpl(target.toString(), {
    method: request.method,
    headers: { "User-Agent": USER_AGENT },
    cf: {
      cacheEverything: true,
      cacheTtl: 2592000,
      cacheTtlByStatus: statusCacheRules(2592000),
    },
  });

  const headers = copyHeaders(upstream, [
    "Content-Type",
    "Content-Length",
    "ETag",
    "Last-Modified",
  ]);
  headers.set("Cache-Control", cacheControlFor(upstream.status, 2592000));
  const body =
    request.method === "HEAD" || upstream.status === 204 || upstream.status === 304
      ? null
      : upstream.body;

  return new Response(body, { status: upstream.status, headers });
}

export async function handleRequest(request, env, fetchImpl = fetch) {
  const url = new URL(request.url);
  const pathname = url.pathname;

  if (pathname === "/" || pathname === "/health") {
    return jsonResponse(healthPayload(env));
  }

  if (request.method !== "GET" && request.method !== "HEAD") {
    return new Response(JSON.stringify({ error: "Method not allowed." }), {
      status: 405,
      headers: { ...JSON_HEADERS, Allow: "GET, HEAD" },
    });
  }

  try {
    if (pathname.startsWith("/proxy/")) {
      return await proxyApi(request, env, pathname, url.searchParams, fetchImpl);
    }
    if (pathname.startsWith("/image/")) {
      return await proxyImage(request, pathname, fetchImpl);
    }
    return jsonResponse({ error: "Endpoint not found." }, 404);
  } catch (err) {
    return jsonResponse(
      { error: err && err.message ? err.message : "Upstream request failed." },
      502
    );
  }
}

export default {
  async fetch(request, env) {
    return handleRequest(request, env);
  },
};
