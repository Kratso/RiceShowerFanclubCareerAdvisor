"""CarrotBlender UDP decoding, the live source, and the probe's UDP path, on synthetic datagrams."""
import asyncio
import shutil
import socket
import sys
import tempfile
import time
import unittest
from pathlib import Path

import msgpack
from Crypto.Cipher import AES

from capture.carrotblender import FIXED_IV, FIXED_KEY, Decoder
from capture.source import CarrotBlenderUdp

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import probe  # noqa: E402

CAREER = {"data_headers": {"result_code": 1}, "data": {"chara_info": {"turn": 7, "speed": 250}, "home_info": {}}}
KEY, IV = bytes(range(32)), bytes(range(16, 32))


def plaintext(obj) -> bytes:
    return b"\x01\x02\x03\x04" + msgpack.packb(obj)          # 4-byte prefix, then msgpack


def encrypt(plain: bytes, key=KEY, iv=IV) -> bytes:
    plain += b"\0" * (-len(plain) % 16)                      # padding: decoder ignores the tail
    return AES.new(key, AES.MODE_CBC, iv=iv).encrypt(plain)


def framed(t: int, payload: bytes) -> bytes:
    return bytes([t]) + len(payload).to_bytes(2, "big") + payload


def multipart(t_header: int, t_chunk: int, data: bytes, size: int) -> list[bytes]:
    chunks = [data[i:i + size] for i in range(0, len(data), size)]
    return [bytes([t_header, len(chunks)])] + [framed(t_chunk, c) for c in chunks]


def encrypted_message(obj, chunk=None, send_key=True) -> list[bytes]:
    key, iv = (KEY, IV) if send_key else (FIXED_KEY, FIXED_IV)
    ct = encrypt(plaintext(obj), key, iv)
    head = [framed(1, KEY), framed(2, IV)] if send_key else []
    return head + (multipart(4, 5, ct, chunk) if chunk else [framed(0, ct)])


def feed_all(dec, dgrams):
    out = []
    for d in dgrams:
        out += dec.feed(d)
    return out


class DecoderTests(unittest.TestCase):
    def test_encrypted_whole_with_sent_key(self):
        [m] = feed_all(Decoder(), encrypted_message(CAREER))
        self.assertEqual(m.kind, "response")
        self.assertEqual(m.data["data"]["chara_info"]["turn"], 7)
        self.assertIn("sent key", m.note)

    def test_encrypted_multipart(self):
        big = {**CAREER, "pad": "x" * 5000}
        [m] = feed_all(Decoder(), encrypted_message(big, chunk=700))
        self.assertEqual(m.data["pad"], "x" * 5000)

    def test_fixed_key_fallback(self):
        [m] = feed_all(Decoder(), encrypted_message(CAREER, send_key=False))
        self.assertEqual(m.kind, "response")
        self.assertIn("fixed key", m.note)

    def test_real_order_fixed_key_sent_after_message(self):
        # What the Steam Global client does: message, then key, then iv, all fixed.
        ct = encrypt(plaintext(CAREER), FIXED_KEY, FIXED_IV)
        dgrams = [framed(0, ct), framed(1, FIXED_KEY), framed(2, FIXED_IV)] * 2
        msgs = feed_all(Decoder(), dgrams)
        self.assertEqual([m.kind for m in msgs], ["response", "response"])

    def test_random_key_sent_after_message_is_retried(self):
        dec = Decoder()
        ct = encrypt(plaintext(CAREER))
        [p] = dec.feed(framed(0, ct))
        self.assertEqual(p.kind, "pending")
        self.assertEqual(dec.feed(framed(1, KEY)), [])
        [m] = dec.feed(framed(2, IV))
        self.assertEqual((m.kind, m.data), ("response", CAREER))

    def test_plain_whole_and_multipart(self):
        dec = Decoder()
        [a] = dec.feed(framed(6, plaintext(CAREER)))
        [b] = feed_all(dec, multipart(7, 8, plaintext(CAREER), 10))
        self.assertEqual(a.data, CAREER)
        self.assertEqual(b.data, CAREER)

    def test_request(self):
        [m] = Decoder().feed(framed(3, b"\0\0\0\0" + b"junk" + msgpack.packb({"command_type": 1})))
        self.assertEqual(m.kind, "request")
        self.assertEqual(m.data, {"command_type": 1})

    def test_chunk_without_header_and_bad_ciphertext(self):
        dec = Decoder()
        [a] = dec.feed(framed(5, b"x" * 32))
        [b] = dec.feed(framed(0, b"y" * 32))
        self.assertEqual((a.kind, b.kind), ("error", "pending"))
        dec.feed(framed(1, KEY))
        [c] = dec.feed(framed(2, IV))                    # retried with the new pair, still garbage
        self.assertEqual(c.kind, "error")
        self.assertIn("cannot decrypt", c.note)


class SourceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_handle_datagram_saves_and_parses(self):
        src = CarrotBlenderUdp(port=0, save=self.tmp, on_log=None)
        for d in encrypted_message(CAREER, chunk=64):
            src.handle_datagram(d)
        [ev] = src.poll()
        self.assertEqual((ev.kind, ev.state.turn), ("state", 7))
        [saved] = self.tmp.glob("*R.msgpack")
        self.assertEqual(msgpack.unpackb(saved.read_bytes(), strict_map_key=False), CAREER)

    def test_real_socket(self):
        src = CarrotBlenderUdp(port=0, on_log=None)
        src.start()
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
                for d in encrypted_message(CAREER, chunk=100):
                    s.sendto(d, ("127.0.0.1", src.port))
            evs = []
            for _ in range(40):
                evs += src.poll()
                if evs:
                    break
                time.sleep(0.05)
        finally:
            src.stop()
        self.assertEqual(evs[0].state.turn, 7)


class ProbeUdpTests(unittest.TestCase):
    def test_probe_decodes_udp(self):
        tmp = Path(tempfile.mkdtemp())
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:   # free for UDP (Windows reserves ranges)
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        a = probe.parse_args(["--port", str(port), "--duration", "1.5", "--out", str(tmp / "out")])

        async def main():
            t = asyncio.create_task(probe.run(a))
            await asyncio.sleep(0.5)
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
                for d in encrypted_message(CAREER, chunk=50):
                    s.sendto(d, ("127.0.0.1", port))
            return await t
        try:
            rec = asyncio.run(main())
            text = (tmp / "out" / "summary.txt").read_text(encoding="utf-8")
            self.assertTrue(any(f.get("career") for f in rec.findings))
            self.assertIn("--source carrotblender", text)
            self.assertTrue(list((tmp / "out" / f"udp-{port}").glob("*.bin")))
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
