import test from "node:test";
import assert from "node:assert/strict";

import {
  buildImageUrl,
  cacheTtlForApiPath,
  handleRequest,
} from "./worker.js";

const ENV = { TMDB_TOKEN: "worker-secret" };

function jsonResponse(body, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

function makeFetch(handler) {
  const calls = [];
  const fetchImpl = async (url, init) => {
    calls.push({ url, init });
    return handler(url, init);
  };
  return { fetchImpl, calls };
}

test("health reports contract version and configured token", async () => {
  const { fetchImpl, calls } = makeFetch(() => jsonResponse({}));
  const res = await handleRequest(new Request("https://worker.test/health"), ENV, fetchImpl);

  assert.equal(res.status, 200);
  assert.equal(res.headers.get("Cache-Control"), "no-store");
  const body = await res.json();
  assert.equal(body.service, "clip-renamer-tmdb-worker");
  assert.equal(body.contract_version, 2);
  assert.equal(body.token_configured, true);
  assert.equal(calls.length, 0);
});

test("health reports a missing token without failing", async () => {
  const { fetchImpl } = makeFetch(() => jsonResponse({}));
  const res = await handleRequest(new Request("https://worker.test/"), {}, fetchImpl);

  const body = await res.json();
  assert.equal(body.token_configured, false);
});

test("person search maps 1:1 and injects the worker token", async () => {
  const { fetchImpl, calls } = makeFetch(() => jsonResponse({ results: [] }));
  const request = new Request(
    "https://worker.test/proxy/search/person?query=samantha&page=1",
    { headers: { Authorization: "Bearer LOCAL_TOKEN" } }
  );

  const res = await handleRequest(request, ENV, fetchImpl);

  assert.equal(res.status, 200);
  assert.equal(
    calls[0].url,
    "https://api.themoviedb.org/3/search/person?query=samantha&page=1"
  );
  assert.equal(calls[0].init.headers.Authorization, "Bearer worker-secret");
  assert.equal(calls[0].init.cf.cacheTtl, 86400);
  assert.equal(calls[0].init.cf.cacheTtlByStatus["200"], 86400);
  assert.equal(calls[0].init.cf.cacheTtlByStatus["400-499"], 0);
  assert.match(res.headers.get("Cache-Control"), /s-maxage=86400/);
  assert.deepEqual(await res.json(), { results: [] });
});

test("person details use the 7-day cache tier", async () => {
  const { fetchImpl, calls } = makeFetch(() => jsonResponse({ id: 123 }));

  await handleRequest(
    new Request("https://worker.test/proxy/person/123"),
    ENV,
    fetchImpl
  );

  assert.equal(calls[0].url, "https://api.themoviedb.org/3/person/123");
  assert.equal(calls[0].init.cf.cacheTtl, 604800);
});

test("movie, tv, multi, and credits paths map 1:1", async () => {
  const paths = [
    ["/proxy/search/movie?query=pushpa", "https://api.themoviedb.org/3/search/movie?query=pushpa"],
    ["/proxy/search/tv?query=pushpa", "https://api.themoviedb.org/3/search/tv?query=pushpa"],
    ["/proxy/search/multi?query=pushpa", "https://api.themoviedb.org/3/search/multi?query=pushpa"],
    ["/proxy/movie/693134/credits", "https://api.themoviedb.org/3/movie/693134/credits"],
    ["/proxy/tv/123/credits", "https://api.themoviedb.org/3/tv/123/credits"],
  ];

  for (const [path, expected] of paths) {
    const { fetchImpl, calls } = makeFetch(() => jsonResponse({}));
    const res = await handleRequest(
      new Request(`https://worker.test${path}`),
      ENV,
      fetchImpl
    );
    assert.equal(res.status, 200);
    assert.equal(calls[0].url, expected);
  }
});

test("proxy refuses to run without a worker token", async () => {
  const { fetchImpl, calls } = makeFetch(() => jsonResponse({}));

  const res = await handleRequest(
    new Request("https://worker.test/proxy/search/person?query=x"),
    {},
    fetchImpl
  );

  assert.equal(res.status, 503);
  assert.equal(calls.length, 0);
  assert.match((await res.json()).error, /TMDB_TOKEN/);
});

test("unknown routes return 404", async () => {
  const { fetchImpl } = makeFetch(() => jsonResponse({}));
  const res = await handleRequest(
    new Request("https://worker.test/api/search"),
    ENV,
    fetchImpl
  );

  assert.equal(res.status, 404);
});

test("non-GET/HEAD methods return 405", async () => {
  const { fetchImpl, calls } = makeFetch(() => jsonResponse({}));
  const res = await handleRequest(
    new Request("https://worker.test/proxy/search/person", { method: "POST" }),
    ENV,
    fetchImpl
  );

  assert.equal(res.status, 405);
  assert.equal(res.headers.get("Allow"), "GET, HEAD");
  assert.equal(calls.length, 0);
});

test("image proxy maps to the requested size and caches for 30 days", async () => {
  const { fetchImpl, calls } = makeFetch(
    () => new Response("img", { status: 200, headers: { "Content-Type": "image/jpeg" } })
  );

  const res = await handleRequest(
    new Request("https://worker.test/image/w185/abc.jpg"),
    ENV,
    fetchImpl
  );

  assert.equal(res.status, 200);
  assert.equal(calls[0].url, "https://image.tmdb.org/t/p/w185/abc.jpg");
  assert.equal(calls[0].init.headers.Authorization, undefined);
  assert.equal(calls[0].init.cf.cacheTtl, 2592000);
  assert.equal(res.headers.get("Content-Type"), "image/jpeg");
  assert.match(res.headers.get("Cache-Control"), /s-maxage=2592000/);
});

test("image proxy defaults to w185 when no size is supplied", async () => {
  const { fetchImpl, calls } = makeFetch(() => new Response("img", { status: 200 }));

  await handleRequest(
    new Request("https://worker.test/image/abc.jpg"),
    ENV,
    fetchImpl
  );

  assert.equal(calls[0].url, "https://image.tmdb.org/t/p/w185/abc.jpg");
});

test("image paths starting with w but not a size are not treated as sizes", async () => {
  const { fetchImpl, calls } = makeFetch(() => new Response("img", { status: 200 }));

  await handleRequest(
    new Request("https://worker.test/image/wxyz.jpg"),
    ENV,
    fetchImpl
  );

  assert.equal(calls[0].url, "https://image.tmdb.org/t/p/w185/wxyz.jpg");
});

test("image proxy does not need TMDB_TOKEN", async () => {
  const { fetchImpl } = makeFetch(() => new Response("img", { status: 200 }));

  const res = await handleRequest(
    new Request("https://worker.test/image/w185/abc.jpg"),
    {},
    fetchImpl
  );

  assert.equal(res.status, 200);
});

test("missing image path returns 400", async () => {
  const { fetchImpl } = makeFetch(() => new Response("img", { status: 200 }));
  const res = await handleRequest(
    new Request("https://worker.test/image/"),
    ENV,
    fetchImpl
  );

  assert.equal(res.status, 400);
});

test("non-200 success statuses are not cached", async () => {
  const { fetchImpl } = makeFetch(() => jsonResponse({ ok: true }, 201));

  const res = await handleRequest(
    new Request("https://worker.test/proxy/person/123"),
    ENV,
    fetchImpl
  );

  assert.equal(res.status, 201);
  assert.equal(res.headers.get("Cache-Control"), "no-store");
});

test("upstream errors are streamed without being cached", async () => {
  const { fetchImpl } = makeFetch(() => jsonResponse({ error: "not found" }, 404));

  const res = await handleRequest(
    new Request("https://worker.test/proxy/person/999"),
    ENV,
    fetchImpl
  );

  assert.equal(res.status, 404);
  assert.equal(res.headers.get("Cache-Control"), "no-store");
  assert.deepEqual(await res.json(), { error: "not found" });
});

test("HEAD requests return no body", async () => {
  const { fetchImpl } = makeFetch(() => jsonResponse({ ok: true }));

  const res = await handleRequest(
    new Request("https://worker.test/proxy/person/123", { method: "HEAD" }),
    ENV,
    fetchImpl
  );

  assert.equal(res.status, 200);
  assert.equal(res.body, null);
});

test("cache TTLs are path-based", () => {
  assert.equal(cacheTtlForApiPath("/proxy/search/person"), 86400);
  assert.equal(cacheTtlForApiPath("/proxy/search/movie"), 86400);
  assert.equal(cacheTtlForApiPath("/proxy/person/123"), 604800);
  assert.equal(cacheTtlForApiPath("/proxy/movie/123/credits"), 3600);
  assert.equal(cacheTtlForApiPath("/proxy/tv/123/credits"), 3600);
  assert.equal(cacheTtlForApiPath("/proxy/configuration"), 3600);
});

test("buildImageUrl handles sizes, defaults, and missing paths", () => {
  assert.equal(
    buildImageUrl("/image/w185/abc.jpg"),
    "https://image.tmdb.org/t/p/w185/abc.jpg"
  );
  assert.equal(
    buildImageUrl("/image/original/abc.jpg"),
    "https://image.tmdb.org/t/p/original/abc.jpg"
  );
  assert.equal(
    buildImageUrl("/image/abc.jpg"),
    "https://image.tmdb.org/t/p/w185/abc.jpg"
  );
  assert.equal(
    buildImageUrl("/image/wxyz.jpg"),
    "https://image.tmdb.org/t/p/w185/wxyz.jpg"
  );
  assert.equal(buildImageUrl("/image/"), null);
});
