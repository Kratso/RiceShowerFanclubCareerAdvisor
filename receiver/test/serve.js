// The Worker on 127.0.0.1 with an in-memory database, for tests/test_reporting.py:
//   node test/serve.js      prints the port; the admin token is "test"
import http from "node:http";
import worker from "../src/index.js";
import {openDb} from "./d1.js";

const env = {DB: openDb(), ADMIN_TOKEN: "test", ACCEPTING: "true"};
http.createServer(async (req, res) => {
  const chunks = [];
  for await (const c of req) chunks.push(c);
  const r = await worker.fetch(new Request("http://127.0.0.1" + req.url, {
    method: req.method, headers: req.headers, body: chunks.length ? Buffer.concat(chunks) : undefined,
  }), env);
  res.writeHead(r.status, Object.fromEntries(r.headers));
  res.end(Buffer.from(await r.arrayBuffer()));
}).listen(0, "127.0.0.1", function () { console.log(this.address().port); });
