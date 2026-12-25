import assert from "node:assert/strict";
import test from "node:test";
import {handle, LIMITS} from "../src/index.js";
import {openDb} from "./d1.js";

const A = "a".repeat(32), B = "b".repeat(32), T = 1_800_000_000;
const ZIP = new Uint8Array([0x50, 0x4b, 3, 4, 9, 9]);
const setup = () => ({DB: openDb(), ADMIN_TOKEN: "secret", ACCEPTING: "true"});
const post = (env, now, {install = A, run = "1", body = ZIP, version = "0.16.0", tester = ""} = {}) =>
  handle(new Request("https://x/v1/reports", {method: "POST", body, headers: {
    "X-Install-Id": install, "X-Run-Id": run, "X-App-Version": version, "X-Tester": tester}}), env, now);
const get = (env, path, headers = {}) => handle(new Request("https://x" + path, {headers}), env, T);
const admin = {Authorization: "Bearer secret"};

test("stores a report, and only the admin token reads it back", async () => {
  const env = setup();
  assert.equal((await post(env, T, {tester: encodeURIComponent("Zoë")})).status, 201);
  const {reports} = await (await get(env, "/v1/reports", admin)).json();
  assert.equal(reports.length, 1);
  assert.equal(reports[0].tester, "Zoë");
  const zip = await get(env, `/v1/reports/${reports[0].id}`, admin);
  assert.deepEqual(new Uint8Array(await zip.arrayBuffer()), ZIP);
  assert.equal((await get(env, `/v1/reports?after=${reports[0].id}`, admin).then(r => r.json())).reports.length, 0);
  for (const headers of [{}, {Authorization: "Bearer nope"}]) {
    assert.equal((await get(env, "/v1/reports", headers)).status, 401);
    assert.equal((await get(env, "/v1/reports/1", headers)).status, 401);
  }
  env.ADMIN_TOKEN = undefined;
  assert.equal((await get(env, "/v1/reports", {Authorization: "Bearer "})).status, 401);
});

test("a career is stored once, and /v1/sent lists only that install's", async () => {
  const env = setup();
  await post(env, T);
  assert.deepEqual(await (await post(env, T + 1)).json(), {ok: true, duplicate: true});
  await post(env, T, {install: B, run: "7"});
  assert.deepEqual((await (await get(env, "/v1/sent", {"X-Install-Id": A})).json()).runs, ["1"]);
  assert.equal((await get(env, "/v1/sent")).status, 400);
});

test("rate limit and daily cap per install", async () => {
  const env = setup();
  await post(env, T);
  const early = await post(env, T + LIMITS.gap - 1, {run: "2"});
  assert.equal(early.status, 429);
  assert.equal(LIMITS.gap, 60);
  assert.equal(early.headers.get("Retry-After"), "60");
  assert.equal((await post(env, T + 1, {install: B})).status, 201);
  for (let i = 1; i < LIMITS.installDay; i++)
    assert.equal((await post(env, T + i * LIMITS.gap, {run: String(i + 1)})).status, 201);
  assert.equal((await post(env, T + 40 * LIMITS.gap, {run: "99"})).status, 429);
  assert.equal((await post(env, T + 2 * 86400, {run: "99"})).status, 201);
});

test("caps on an install's total, everyone's day and storage", async () => {
  const fill = (env, n, install, received, size) => {
    const st = env.DB.raw.prepare("INSERT INTO reports (install,run,version,tester,received,size,body) VALUES (?,?,'1','',?,?,x'00')");
    for (let i = 0; i < n; i++) st.run(install(i), String(1000 + i), received, size);
  };
  let env = setup();
  fill(env, LIMITS.installTotal, () => A, 0, 1);
  assert.equal((await post(env, T)).status, 429);
  env = setup();
  fill(env, LIMITS.allDay, i => i.toString(16).padStart(32, "0"), T - 10, 1);
  assert.equal((await post(env, T)).status, 429);
  env = setup();
  fill(env, 1, () => B, 0, LIMITS.stored);
  assert.equal((await post(env, T)).status, 429);
});

test("refuses bad input", async () => {
  const env = setup();
  assert.equal((await post(env, T, {body: new Uint8Array(LIMITS.bytes + 1)})).status, 413);
  assert.equal((await post(env, T, {body: "hello"})).status, 400);
  assert.equal((await post(env, T, {install: "x"})).status, 400);
  assert.equal((await post(env, T, {run: "../1"})).status, 400);
  assert.equal((await post(env, T, {tester: "%"})).status, 201);
  assert.equal((await get(env, "/")).status, 404);
});

test("ACCEPTING=false turns everyone off, but the reports stay readable", async () => {
  const env = setup();
  await post(env, T);
  env.ACCEPTING = "false";
  assert.equal((await post(env, T, {run: "2"})).status, 410);
  assert.equal((await get(env, "/v1/sent", {"X-Install-Id": A})).status, 410);
  assert.equal((await get(env, "/v1/reports", admin)).status, 200);
});
