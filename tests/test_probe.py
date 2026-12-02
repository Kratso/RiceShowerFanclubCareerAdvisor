"""tools/probe.py against fake feeds: a DLL that POSTs, a server that pushes, a websocket server."""
import asyncio
import base64
import hashlib
import shutil
import socket
import sys
import tempfile
import unittest
from pathlib import Path

import msgpack

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))

import probe  # noqa: E402

CAREER = {"data_headers": {"result_code": 1}, "data": {"chara_info": {"turn": 12, "speed": 300}, "home_info": {}}}


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class ProbeBase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.port = free_port()

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def run_probe(self, peer, duration=1.5, wait=0.5):
        """Run the probe and `peer` (an async fake game/feed) together."""
        a = probe.parse_args(["--port", str(self.port), "--duration", str(duration),
                              "--wait", str(wait), "--out", str(self.tmp / "out")])

        async def main():
            t = asyncio.create_task(probe.run(a))
            await asyncio.sleep(0.3)
            await peer()
            return await t
        rec = asyncio.run(main())
        return rec, (self.tmp / "out" / "summary.txt").read_text(encoding="utf-8")


class Analyse(unittest.TestCase):
    def test_msgpack_career(self):
        desc, obj = probe.analyse(msgpack.packb(CAREER))
        self.assertIn("CAREER DATA", desc)
        self.assertEqual(obj["data"]["chara_info"]["turn"], 12)

    def test_request_prefix(self):
        desc, _ = probe.analyse(b"\0" * 170 + msgpack.packb({"command_type": 1}))
        self.assertIn("prefix", desc)

    def test_json_with_base64_msgpack(self):
        body = ('{"type":"response","data":"%s"}' % base64.b64encode(msgpack.packb(CAREER)).decode()).encode()
        desc, obj = probe.analyse(body)
        self.assertIn("base64 msgpack", desc)
        self.assertIn("CAREER DATA", desc)

    def test_unknown(self):
        desc, obj = probe.analyse(b"\xff\x00garbage" * 3)
        self.assertIsNone(obj)
        self.assertIn("unknown", desc)


class ListenMode(ProbeBase):
    def test_records_http_posts(self):
        body = msgpack.packb(CAREER)

        async def game_posts():
            r, w = await asyncio.open_connection("127.0.0.1", self.port)
            for path in ("/notify/request", "/notify/response"):
                w.write((f"POST {path} HTTP/1.1\r\nHost: x\r\nContent-Length: {len(body)}\r\n\r\n").encode() + body)
                await w.drain()
                self.assertIn(b"200", await r.readuntil(b"\r\n\r\n"))
            w.close()

        rec, text = self.run_probe(game_posts)
        self.assertIn("LISTEN", text)
        self.assertIn("relay --relay-port", text)
        self.assertEqual(len(list((self.tmp / "out").glob("*R.msgpack"))), 1)
        self.assertEqual(len(list((self.tmp / "out").glob("*Q.msgpack"))), 1)

    def test_records_raw_msgpack_stream(self):
        async def game_streams():
            _, w = await asyncio.open_connection("127.0.0.1", self.port)
            w.write(msgpack.packb(CAREER) + msgpack.packb({"x": 1}))
            await w.drain()
            w.close()

        rec, text = self.run_probe(game_streams)
        self.assertEqual(sum(f.get("body", False) for f in rec.findings), 2)
        self.assertIn("raw-tcp", text)


class ConnectMode(ProbeBase):
    def test_reads_pushed_msgpack(self):
        async def feed(reader, writer):
            writer.write(msgpack.packb(CAREER))
            await writer.drain()
            await asyncio.sleep(0.2)
            writer.close()

        rec, text = self._with_server(feed)
        self.assertIn("CONNECT", text)
        self.assertTrue(any(f["career"] for f in rec.findings))

    def test_websocket_feed(self):
        async def ws_server(reader, writer):
            try:
                head = await reader.readuntil(b"\r\n\r\n")
            except (asyncio.IncompleteReadError, ConnectionError):
                return                          # the probe's plain-TCP attempt hung up
            if b"Upgrade: websocket" not in head:
                await asyncio.sleep(2)          # silent plain connection
                writer.close()
                return
            key = [l.split(b": ")[1] for l in head.split(b"\r\n") if l.lower().startswith(b"sec-websocket-key")][0]
            acc = base64.b64encode(hashlib.sha1(key + b"258EAFA5-E914-47DA-95CA-C5AB0DC85B11").digest())
            writer.write(b"HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                         b"Sec-WebSocket-Accept: " + acc + b"\r\n\r\n")
            data = msgpack.packb(CAREER)
            writer.write(bytes([0x82, 126]) + len(data).to_bytes(2, "big") + data)   # binary frame
            writer.write(bytes([0x88, 0]))                                           # close
            await writer.drain()
            writer.close()

        rec, text = self._with_server(ws_server)
        self.assertIn("WEBSOCKET accepted", text)
        self.assertTrue(any(f["career"] and f["channel"] == "ws-binary" for f in rec.findings))

    def _with_server(self, handler):
        a = probe.parse_args(["--port", str(self.port), "--duration", "2.5", "--wait", "0.5",
                              "--out", str(self.tmp / "out")])

        async def main():
            server = await asyncio.start_server(handler, "127.0.0.1", self.port)
            try:
                return await probe.run(a)
            finally:
                server.close()
        rec = asyncio.run(main())
        return rec, (self.tmp / "out" / "summary.txt").read_text(encoding="utf-8")


if __name__ == "__main__":
    unittest.main()
