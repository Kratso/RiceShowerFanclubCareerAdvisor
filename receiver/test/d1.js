// The part of Cloudflare's D1 API the Worker uses, over Node's built-in SQLite (Node 22.5+).
import {readFileSync} from "node:fs";
import {DatabaseSync} from "node:sqlite";

export function openDb() {
  const db = new DatabaseSync(":memory:");
  db.exec(readFileSync(new URL("../schema.sql", import.meta.url), "utf8"));
  return {
    raw: db,
    prepare(sql) {
      const order = [];                 // Node binds ?1 by name, D1 by position: spell the repeats out
      const st = db.prepare(sql.replace(/\?(\d+)/g, (_, n) => (order.push(n - 1), "?")));
      let args = [];
      const api = {
        bind(...a) { a = a.map(x => x instanceof ArrayBuffer ? new Uint8Array(x) : x);
          args = order.length ? order.map(i => a[i]) : a;
          return api; },
        async first() { return st.get(...args) ?? null; },
        async all() { return {results: st.all(...args)}; },
        async run() { return {meta: {changes: Number(st.run(...args).changes)}}; },
      };
      return api;
    },
  };
}
