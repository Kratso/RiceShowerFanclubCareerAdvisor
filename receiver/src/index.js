// Receives career reports from Rice Shower Advisor (gm/reporting.py) and keeps them in D1.
//
//   POST /v1/reports       one career's zip. Headers: X-Install-Id, X-Run-Id, X-App-Version, X-Tester
//   GET  /v1/sent          the run ids already stored for X-Install-Id
//   GET  /v1/reports       list (?after=<id>), needs Authorization: Bearer <ADMIN_TOKEN>
//   GET  /v1/reports/<id>  one zip, same token
//
// The app limits itself too, but anyone can call this URL, so every cap is enforced here.

export const LIMITS = {
  bytes: 1024 * 1024,              // one report
  gap: 60,                         // seconds between reports of one install
  installDay: 12,                  // per install in 24 hours (the app stops at 10)
  installTotal: 250,               // per install, ever (the app stops at 200)
  allDay: 300,                     // everyone together in 24 hours
  stored: 400 * 1024 * 1024,       // everything kept (a free D1 database holds 500 MB)
};
const DAY = 86400;
const PAGE = 100;
const INSTALL = /^[0-9a-f]{32}$/;
const RUN = /^\d{1,20}$/;
const VERSION = /^\d+(\.\d+){0,3}$/;

const json = (status, body, headers = {}) =>
  new Response(JSON.stringify(body), {
    status, headers: {"Content-Type": "application/json", "Cache-Control": "no-store", ...headers},
  });

async function isAdmin(request, env) {
  if (!env.ADMIN_TOKEN) return false;
  const given = (request.headers.get("Authorization") || "").replace(/^Bearer /, "");
  const digest = async s => new Uint8Array(await crypto.subtle.digest("SHA-256", new TextEncoder().encode(s)));
  const [a, b] = await Promise.all([digest(given), digest(env.ADMIN_TOKEN)]);
  let diff = 0;
  for (let i = 0; i < a.length; i++) diff |= a[i] ^ b[i];
  return diff === 0;
}

/** The body, or null once it passes `max` bytes (Content-Length can be missing or wrong). */
async function readBody(request, max) {
  if (Number(request.headers.get("Content-Length") || 0) > max) return null;
  const parts = [];
  let size = 0;
  if (request.body) {
    const reader = request.body.getReader();
    for (;;) {
      const {done, value} = await reader.read();
      if (done) break;
      size += value.byteLength;
      if (size > max) { await reader.cancel(); return null; }
      parts.push(value);
    }
  }
  const out = new Uint8Array(size);
  let at = 0;
  for (const p of parts) { out.set(p, at); at += p.byteLength; }
  return out;
}

function testerName(request) {
  try {
    return decodeURIComponent(request.headers.get("X-Tester") || "").replace(/[\u0000-\u001f\u007f]/g, "").trim().slice(0, 40);
  } catch { return ""; }
}

async function receive(request, env, now) {
  if (env.ACCEPTING !== "true") return json(410, {error: "not accepting reports"});
  const install = request.headers.get("X-Install-Id") || "";
  const run = request.headers.get("X-Run-Id") || "";
  const version = request.headers.get("X-App-Version") || "";
  if (!INSTALL.test(install) || !RUN.test(run) || !VERSION.test(version)) return json(400, {error: "bad headers"});
  const body = await readBody(request, LIMITS.bytes);
  if (!body) return json(413, {error: "too large"});
  if (body[0] !== 0x50 || body[1] !== 0x4b || body[2] !== 3 || body[3] !== 4) return json(400, {error: "not a zip"});

  const known = await env.DB.prepare("SELECT id FROM reports WHERE install = ? AND run = ?").bind(install, run).first();
  if (known) return json(200, {ok: true, duplicate: true});

  // One statement, so parallel requests can't slip past a cap between a check and the insert.
  const result = await env.DB.prepare(`
    INSERT OR IGNORE INTO reports (install, run, version, tester, received, size, body)
    SELECT ?1, ?2, ?3, ?4, ?5, ?6, ?7
    WHERE (SELECT COUNT(*) FROM reports WHERE install = ?1 AND received > ?5 - ${LIMITS.gap}) = 0
      AND (SELECT COUNT(*) FROM reports WHERE install = ?1 AND received > ?5 - ${DAY}) < ${LIMITS.installDay}
      AND (SELECT COUNT(*) FROM reports WHERE install = ?1) < ${LIMITS.installTotal}
      AND (SELECT COUNT(*) FROM reports WHERE received > ?5 - ${DAY}) < ${LIMITS.allDay}
      AND (SELECT COALESCE(SUM(size), 0) FROM reports) + ?6 <= ${LIMITS.stored}`)
    .bind(install, run, version, testerName(request), now, body.byteLength, body.buffer).run();
  if (result.meta.changes) return json(201, {ok: true});
  const recent = await env.DB.prepare("SELECT received FROM reports WHERE install = ? AND received > ? LIMIT 1")
    .bind(install, now - LIMITS.gap).first();
  return json(429, {error: "limit reached"}, {"Retry-After": recent ? String(LIMITS.gap) : "3600"});
}

async function sent(request, env) {
  if (env.ACCEPTING !== "true") return json(410, {error: "not accepting reports"});
  const install = request.headers.get("X-Install-Id") || "";
  if (!INSTALL.test(install)) return json(400, {error: "bad headers"});
  const {results} = await env.DB.prepare("SELECT run FROM reports WHERE install = ?").bind(install).all();
  return json(200, {ok: true, runs: results.map(r => r.run)});
}

async function list(url, env) {
  const after = Number(url.searchParams.get("after") || 0);
  if (!Number.isSafeInteger(after) || after < 0) return json(400, {error: "bad after"});
  const {results} = await env.DB.prepare(
    "SELECT id, install, run, version, tester, received, size FROM reports WHERE id > ? ORDER BY id LIMIT ?")
    .bind(after, PAGE).all();
  return json(200, {ok: true, reports: results, more: results.length === PAGE});
}

async function download(id, env) {
  const row = await env.DB.prepare("SELECT body FROM reports WHERE id = ?").bind(Number(id)).first();
  if (!row) return json(404, {error: "not found"});
  return new Response(new Uint8Array(row.body), {
    headers: {"Content-Type": "application/zip", "Cache-Control": "no-store"},
  });
}

export async function handle(request, env, now = Math.floor(Date.now() / 1000)) {
  const url = new URL(request.url);
  const one = url.pathname.match(/^\/v1\/reports\/(\d{1,15})$/);
  if (request.method === "POST" && url.pathname === "/v1/reports") return receive(request, env, now);
  if (request.method === "GET" && url.pathname === "/v1/sent") return sent(request, env);
  if (request.method === "GET" && (one || url.pathname === "/v1/reports")) {
    if (!await isAdmin(request, env)) return json(401, {error: "unauthorized"});
    return one ? download(one[1], env) : list(url, env);
  }
  return json(404, {error: "not found"});
}

export default {
  async fetch(request, env) {
    try {
      return await handle(request, env);
    } catch (e) {
      console.error(e);
      return json(500, {error: "server error"});
    }
  },
};
