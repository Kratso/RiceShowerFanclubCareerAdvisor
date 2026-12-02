"""CarrotBlender (Steam Global) wire protocol: UDP datagrams to 127.0.0.1:17229.

Reverse-documented from UmaLauncher-Global's receiver (umalauncher/carrotjuicer.py)
and the strings in CarrotBlender.dll. Byte 0 of each datagram is the message type:

    0  encrypted message, whole           5  encrypted chunk
    1  AES key                            6  plaintext message, whole
    2  AES IV                             7  plaintext multipart header
    3  plaintext request (JSON-ish)       8  plaintext chunk
    4  encrypted multipart header

Types 4 and 7: byte 1 = number of chunks that follow. Every other type:
bytes 1-2 = big-endian payload length, then the payload.
Encrypted data is AES-CBC over the whole reassembled message. Observed on the
real client (2026-12-02): the key/IV datagrams come AFTER their message, and they
are always the fixed key/IV compiled into the DLL. The decoder tries the latest
sent key and the fixed key at once; if both fail, it holds the message and
retries when a new key + IV pair arrives (in case a later build randomises them).
Decrypted or plaintext messages start with a 4-byte prefix, then msgpack;
trailing CBC padding is ignored by reading only the first msgpack object.

VERIFY against real captures: the probe saves every raw datagram for that.
"""
from __future__ import annotations

import io
from dataclasses import dataclass

import msgpack

FIXED_KEY = b"CarrotBlender-Fixed-AES256-Key!!"     # 32 bytes, from CarrotBlender.dll strings
FIXED_IV = b"CarrotBlenderIV0"                      # 16 bytes
PREFIX = 4
DEFAULT_PORT = 17229

TYPE_NAMES = {0: "enc-full", 1: "key", 2: "iv", 3: "request", 4: "enc-multipart-header", 5: "enc-chunk",
              6: "plain-full", 7: "plain-multipart-header", 8: "plain-chunk"}


@dataclass
class Message:
    kind: str                 # "response" | "request" | "error"
    data: object = None       # decoded msgpack (dict) when ok
    plaintext: bytes = b""    # bytes after decryption, before the 4-byte prefix strip
    note: str = ""            # how it was decoded / what went wrong


def _aes_cbc_decrypt(key: bytes, iv: bytes, data: bytes) -> bytes:
    from Crypto.Cipher import AES
    usable = len(data) - len(data) % 16
    return AES.new(key, AES.MODE_CBC, iv=iv).decrypt(data[:usable])


def unpack_plain(plain: bytes, skip: int = PREFIX):
    """First msgpack object after `skip` bytes (trailing padding ignored)."""
    up = msgpack.Unpacker(io.BytesIO(plain[skip:]), raw=False, strict_map_key=False)
    return up.unpack()


def decode_request(payload: bytes):
    """Type 3: UmaLauncher strips 4 bytes, then takes the first msgpack dict it can find."""
    body = payload[PREFIX:]
    for start in range(min(len(body), 512)):
        try:
            obj = msgpack.Unpacker(io.BytesIO(body[start:]), raw=False, strict_map_key=False).unpack()
        except Exception:  # noqa: BLE001
            continue
        if isinstance(obj, dict) and obj:
            return obj, start
    raise ValueError("no msgpack dict in request")


class Decoder:
    """Feed raw datagrams in arrival order; get back finished messages."""

    def __init__(self, fixed_key: bytes = FIXED_KEY, fixed_iv: bytes = FIXED_IV):
        self.fixed_key, self.fixed_iv = fixed_key, fixed_iv
        self.key: bytes | None = None
        self.iv: bytes | None = None
        self._parts: list[bytes] | None = None
        self._left = 0
        self._encrypted = False
        self._pending: bytes | None = None     # encrypted message waiting for its key/iv
        self._fresh_key = self._fresh_iv = False
        self.counts: dict[str, int] = {}

    # -- framing
    @staticmethod
    def frame(dgram: bytes) -> tuple[int, bytes]:
        t = dgram[0]
        if t in (4, 7):
            return t, dgram[1:]
        n = (dgram[1] << 8) | dgram[2] if len(dgram) >= 3 else 0
        return t, dgram[3:3 + n]

    def feed(self, dgram: bytes) -> list[Message]:
        if not dgram:
            return []
        t, payload = self.frame(dgram)
        name = TYPE_NAMES.get(t, f"type-{t}")
        self.counts[name] = self.counts.get(name, 0) + 1
        if t in (1, 2):
            if t == 1:
                self.key, self._fresh_key = payload, True
            else:
                self.iv, self._fresh_iv = payload, True
            if self._pending is not None and self._fresh_key and self._fresh_iv:
                data, self._pending = self._pending, None
                self._fresh_key = self._fresh_iv = False
                return [self._finish(data, encrypted=True, retry=True)]
        elif t in (0, 6):
            return [self._finish(payload, encrypted=t == 0)]
        elif t in (4, 7):
            self._parts, self._left, self._encrypted = [], payload[0] if payload else 0, t == 4
            if self._left == 0:
                return [Message("error", note=f"{name} announced 0 chunks")]
        elif t in (5, 8):
            if self._parts is None:
                return [Message("error", note=f"{name} without a multipart header (dropped)")]
            self._parts.append(payload)
            self._left -= 1
            if self._left <= 0:
                data, enc = b"".join(self._parts), self._encrypted
                self._parts = None
                return [self._finish(data, encrypted=enc)]
        elif t == 3:
            try:
                obj, off = decode_request(payload)
                return [Message("request", obj, payload, f"plaintext request (msgpack at +{PREFIX + off})")]
            except Exception as e:  # noqa: BLE001
                return [Message("error", plaintext=payload, note=f"request: {e}")]
        else:
            return [Message("error", plaintext=payload, note=f"unknown message type {t}")]
        return []

    def _finish(self, data: bytes, encrypted: bool, retry: bool = False) -> Message:
        if not encrypted:
            try:
                return Message("response", unpack_plain(data), data, "plaintext")
            except Exception as e:  # noqa: BLE001
                return Message("error", plaintext=data, note=f"plaintext not msgpack: {e}")
        tried = []
        if self.key and self.iv:
            tried.append(("sent key/iv", self.key, self.iv))
        if (self.key, self.iv) != (self.fixed_key, self.fixed_iv):
            tried.append(("fixed key/iv", self.fixed_key, self.fixed_iv))
        if not retry:
            self._fresh_key = self._fresh_iv = False
        errors = []
        for label, key, iv in tried:
            try:
                plain = _aes_cbc_decrypt(key, iv, data)
                obj = unpack_plain(plain)
                if isinstance(obj, (dict, list)):
                    return Message("response", obj, plain, f"AES-CBC with {label}, {len(data)} B")
                errors.append(f"{label}: decrypted to {type(obj).__name__}, not a packet")
            except Exception as e:  # noqa: BLE001
                errors.append(f"{label}: {type(e).__name__}: {e}")
        if not retry:
            self._pending = data           # maybe its own key/iv is still on the way
            return Message("pending", plaintext=data, note="cannot decrypt yet; waiting for key/iv ("
                           + "; ".join(errors) + ")")
        return Message("error", plaintext=data, note="cannot decrypt (" + "; ".join(errors) + ")")
