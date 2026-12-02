"""Phase 0 probe: find out how the in-game DLL hands out decrypted packets.

Steam Global tools (Trackside's "Companion feed", Hachimi Edge + CarrotBlender) use
local port 17229; old CarrotJuicer used 4693. Nobody documents which side listens
or what the messages look like, so this records whatever happens and reports it.

Per port:
  * something already listens (e.g. Trackside serving a feed) -> CONNECT mode:
    read what it pushes; if it stays silent, try an HTTP GET and a websocket upgrade.
  * nothing listens (the DLL is a client that POSTs)           -> LISTEN mode:
    accept connections, answer HTTP requests with 200, record bodies / raw bytes.

Everything goes to captures/probe-<time>/ (raw files + log.txt + decoded .json),
in the same <ns>R.msgpack / <ns>Q.msgpack naming that tools/dump_keys.py reads.

    py tools\\probe.py                       # ports 17229 and 4693, run until Ctrl+C
    py tools\\probe.py --port 17229 --duration 600
    py tools\\probe.py --game-dir "D:\\SteamLibrary\\steamapps\\common\\UmamusumePrettyDerby"

Order matters: close UmaLauncher (it would hold the port), launch the game FIRST
and wait for the title screen (a feed that is a server must bind the port before
the probe does), then start the probe, play a turn or two (train once), Ctrl+C.
"""
from __future__ import annotations

import argparse
import asyncio
import base64
import json
import os
import re
import subprocess
import sys
import time
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

try:
    import msgpack
except ImportError:
    sys.exit("pip install msgpack")

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from capture.carrotblender import TYPE_NAMES, Decoder  # noqa: E402

DEFAULT_PORTS = (17229, 4693)
REQUEST_PREFIX = 170           # CarrotJuicer request dumps carry a 170-byte header
HTTP_METHODS = (b"GET ", b"POST ", b"PUT ", b"PATCH ", b"DELETE ", b"HEAD ", b"OPTIONS ")
CAREER_HINTS = ("chara_info", "home_info", "command_info_array", "single_mode")


# ---------------------------------------------------------------- decoding

def _keys(obj, limit=12) -> str:
    if isinstance(obj, dict):
        ks = list(obj)
        return "{" + ", ".join(map(str, ks[:limit])) + (", ..." if len(ks) > limit else "") + "}"
    if isinstance(obj, list):
        return f"list[{len(obj)}]"
    return type(obj).__name__


def _career_hits(obj) -> list[str]:
    """Which career-looking keys appear in the top two levels."""
    found = []
    def visit(o, depth):
        if depth > 2 or not isinstance(o, dict):
            return
        for k, v in o.items():
            if any(h in str(k) for h in CAREER_HINTS):
                found.append(str(k))
            visit(v, depth + 1)
    visit(obj, 0)
    return sorted(set(found))


def _msgpack_stream(raw: bytes) -> list:
    """Every msgpack object in `raw` when it is exactly a concatenation of them."""
    up = msgpack.Unpacker(raw=False, strict_map_key=False)
    up.feed(raw)
    objs = list(up)
    if not objs or up.tell() != len(raw):
        raise ValueError("not a clean msgpack stream")
    # Any ASCII text is a valid stream of msgpack fixints; real packets are maps/lists.
    if not all(isinstance(o, (dict, list)) for o in objs):
        raise ValueError("stream of scalars, not packets")
    return objs


def analyse(raw: bytes) -> tuple[str, object | None]:
    """Guess the encoding of one body/payload. Returns (description, decoded or None)."""
    if not raw:
        return "empty", None
    attempts = []
    try:
        obj = msgpack.unpackb(raw, raw=False, strict_map_key=False)
        attempts.append(("msgpack", obj))
    except Exception:  # noqa: BLE001
        pass
    if not attempts and len(raw) > REQUEST_PREFIX:
        try:
            obj = msgpack.unpackb(raw[REQUEST_PREFIX:], raw=False, strict_map_key=False)
            attempts.append((f"msgpack after {REQUEST_PREFIX}-byte prefix (CarrotJuicer request)", obj))
        except Exception:  # noqa: BLE001
            pass
    if not attempts:
        try:
            objs = _msgpack_stream(raw)
            if len(objs) > 1:
                attempts.append((f"msgpack stream of {len(objs)} objects", objs))
        except Exception:  # noqa: BLE001
            pass
    if not attempts:
        try:
            attempts.append(("json", json.loads(raw.decode("utf-8"))))
        except Exception:  # noqa: BLE001
            pass
    if not attempts:
        try:
            lines = [json.loads(l) for l in raw.decode("utf-8").splitlines() if l.strip()]
            if len(lines) > 1:
                attempts.append((f"json lines ({len(lines)})", lines))
        except Exception:  # noqa: BLE001
            pass
    if not attempts:
        head = raw[:24].hex(" ")
        printable = sum(32 <= b < 127 for b in raw[:200]) / min(len(raw), 200)
        return f"unknown binary ({len(raw)} B, {printable:.0%} printable, starts {head})", None
    kind, obj = attempts[0]
    # JSON wrappers sometimes carry msgpack as base64.
    if kind == "json" and isinstance(obj, dict):
        for k, v in obj.items():
            if isinstance(v, str) and len(v) > 40:
                try:
                    inner = msgpack.unpackb(base64.b64decode(v, validate=True), raw=False, strict_map_key=False)
                    kind += f" with base64 msgpack in '{k}'"
                    obj = {**obj, k: inner}
                    break
                except Exception:  # noqa: BLE001
                    continue
    hits = _career_hits(obj if not isinstance(obj, list) else (obj[0] if obj else {}))
    desc = f"{kind}, {len(raw)} B, top {_keys(obj)}"
    if hits:
        desc += f"  CAREER DATA: {', '.join(hits)}"
    return desc, obj


# ---------------------------------------------------------------- recording

@dataclass
class Recorder:
    out: Path
    quiet: bool = False
    findings: list[dict] = field(default_factory=list)

    def __post_init__(self):
        self.out.mkdir(parents=True, exist_ok=True)
        self._log = open(self.out / "log.txt", "a", encoding="utf-8")

    def log(self, msg: str) -> None:
        line = f"{time.strftime('%H:%M:%S')} {msg}"
        self._log.write(line + "\n")
        self._log.flush()
        if not self.quiet:
            print(line, flush=True)

    def body(self, port: int, channel: str, raw: bytes, path: str = "", headers: dict | None = None) -> None:
        """Save one message. `channel` = how it arrived (http-post, push, ws, ...)."""
        kind = "R" if path.rstrip("/").endswith("response") else "Q" if path.rstrip("/").endswith("request") else "X"
        name = f"{time.time_ns()}{kind}"
        (self.out / f"{name}.msgpack").write_bytes(raw)
        desc, obj = analyse(raw)
        if obj is not None:
            try:
                (self.out / f"{name}.json").write_text(
                    json.dumps(obj, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
            except Exception:  # noqa: BLE001
                pass
        self.findings.append({"port": port, "channel": channel, "path": path, "desc": desc, "body": True,
                              "career": "CAREER DATA" in desc, "headers": headers or {}})
        self.log(f"[{port}] {channel} {path or ''} -> {name}: {desc}")

    def note(self, port: int, channel: str, desc: str) -> None:
        self.findings.append({"port": port, "channel": channel, "path": "", "desc": desc, "career": False})
        self.log(f"[{port}] {channel}: {desc}")

    def close(self) -> None:
        self._log.close()


# ---------------------------------------------------------------- port owners

def port_owners(ports, proto: str = "TCP") -> dict[int, str]:
    """port -> 'name.exe (pid N)' for ports something LISTENs on (TCP) or is bound to (UDP)."""
    out: dict[int, str] = {}
    try:
        text = subprocess.run(["netstat", "-ano", "-p", proto], capture_output=True, text=True, timeout=10).stdout
    except (OSError, subprocess.SubprocessError):
        return out
    rx = (r"\s*TCP\s+\S+:(\d+)\s+\S+\s+LISTENING\s+(\d+)" if proto == "TCP"
          else r"\s*UDP\s+\S+:(\d+)\s+\S+\s+(\d+)")
    for line in text.splitlines():
        m = re.match(rx, line)
        if m and int(m.group(1)) in ports:
            out[int(m.group(1))] = f"{_process_name(int(m.group(2)))} (pid {m.group(2)})"
    return out


# ---------------------------------------------------------------- UDP (CarrotBlender)

class UdpProbe(asyncio.DatagramProtocol):
    """Record every datagram raw and run it through the CarrotBlender decoder."""

    def __init__(self, port: int, rec: Recorder):
        self.port, self.rec = port, rec
        self.decoder = Decoder()
        self.n = 0
        self.raw_dir = rec.out / f"udp-{port}"
        self.raw_dir.mkdir(exist_ok=True)

    def datagram_received(self, data: bytes, addr) -> None:
        self.n += 1
        t = data[0] if data else -1
        (self.raw_dir / f"{self.n:06d}_t{t}.bin").write_bytes(data)
        if self.n <= 20 or self.n % 100 == 0:
            self.rec.log(f"[{self.port}] UDP #{self.n} from {addr[0]}:{addr[1]} type {t} "
                         f"({TYPE_NAMES.get(t, '?')}) {len(data)} B")
        for m in self.decoder.feed(data):
            if m.kind in ("error", "pending"):
                self.rec.note(self.port, f"udp-carrotblender {m.kind}", m.note)
            else:
                self.rec.body(self.port, f"udp-carrotblender ({m.note})",
                              msgpack.packb(m.data, use_bin_type=True), m.kind)

    def error_received(self, exc) -> None:
        self.rec.log(f"[{self.port}] UDP error: {exc!r}")


def _process_name(pid: int) -> str:
    try:
        text = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/FO", "CSV", "/NH"],
                              capture_output=True, text=True, timeout=10).stdout
        m = re.match(r'"([^"]+)"', text.strip())
        return m.group(1) if m else "?"
    except (OSError, subprocess.SubprocessError):
        return "?"


async def is_listening(host: str, port: int) -> bool:
    try:
        _, w = await asyncio.wait_for(asyncio.open_connection(host, port), 1.5)
    except (OSError, asyncio.TimeoutError):
        return False
    w.close()
    return True


# ---------------------------------------------------------------- HTTP helpers

async def read_http_message(reader: asyncio.StreamReader, first: bytes = b"") -> tuple[str, dict, bytes] | None:
    """Read one HTTP/1.x request or response: (start line, headers, body)."""
    buf = first
    while b"\r\n\r\n" not in buf:
        chunk = await reader.read(65536)
        if not chunk:
            return None if not buf else (buf.decode("latin-1").split("\r\n")[0], {}, b"")
        buf += chunk
    head, rest = buf.split(b"\r\n\r\n", 1)
    lines = head.decode("latin-1").split("\r\n")
    headers = {}
    for l in lines[1:]:
        if ":" in l:
            k, v = l.split(":", 1)
            headers[k.strip().lower()] = v.strip()
    if headers.get("transfer-encoding", "").lower() == "chunked":
        body, data = b"", rest
        while True:
            while b"\r\n" not in data:
                data += await reader.read(65536)
            size_line, data = data.split(b"\r\n", 1)
            size = int(size_line.split(b";")[0], 16)
            while len(data) < size + 2:
                data += await reader.read(65536)
            body += data[:size]
            data = data[size + 2:]
            if size == 0:
                break
        return lines[0], headers, body
    length = int(headers.get("content-length", 0) or 0)
    body = rest
    while len(body) < length:
        chunk = await reader.read(length - len(body))
        if not chunk:
            break
        body += chunk
    return lines[0], headers, body[:length] if length else body


# ---------------------------------------------------------------- websocket (client side, minimal)

async def ws_read_frames(reader: asyncio.StreamReader, writer: asyncio.StreamWriter, on_payload):
    """Read server frames until close; reassemble fragmented messages; answer pings."""
    msg, opcode0 = b"", 0
    while True:
        h = await reader.readexactly(2)
        fin, op = h[0] & 0x80, h[0] & 0x0F
        n = h[1] & 0x7F
        if n == 126:
            n = int.from_bytes(await reader.readexactly(2), "big")
        elif n == 127:
            n = int.from_bytes(await reader.readexactly(8), "big")
        mask = await reader.readexactly(4) if h[1] & 0x80 else None
        data = await reader.readexactly(n)
        if mask:
            data = bytes(b ^ mask[i % 4] for i, b in enumerate(data))
        if op == 0x8:
            return
        if op == 0x9:                               # ping -> pong (client frames must be masked)
            writer.write(_ws_frame(0xA, data))
            await writer.drain()
            continue
        if op in (0x1, 0x2):
            msg, opcode0 = data, op
        elif op == 0x0:
            msg += data
        if fin and op in (0x0, 0x1, 0x2):
            await on_payload(msg, "ws-text" if opcode0 == 0x1 else "ws-binary")
            msg = b""


def _ws_frame(op: int, data: bytes) -> bytes:
    mask = os.urandom(4)
    n = len(data)
    head = bytes([0x80 | op])
    head += bytes([0x80 | n]) if n < 126 else bytes([0x80 | 126]) + n.to_bytes(2, "big")
    return head + mask + bytes(b ^ mask[i % 4] for i, b in enumerate(data))


# ---------------------------------------------------------------- LISTEN mode

async def listen(host: str, port: int, rec: Recorder) -> asyncio.base_events.Server:
    async def handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
        peer = writer.get_extra_info("peername")
        rec.log(f"[{port}] connection from {peer}")
        try:
            first = await asyncio.wait_for(reader.read(65536), 30)
        except asyncio.TimeoutError:
            rec.note(port, "listen", "client connected but sent nothing for 30 s")
            writer.close()
            return
        if not first:
            writer.close()
            return
        try:
            if first.startswith(HTTP_METHODS):
                while first is not None:
                    msg = await read_http_message(reader, first)
                    first = None
                    if msg is None:
                        break
                    start, headers, body = msg
                    method, path = (start.split(" ") + ["", ""])[:2]
                    rec.log(f"[{port}] HTTP {start}  headers: {json.dumps(headers)}")
                    if body:
                        rec.body(port, f"http-{method.lower()}", body, path, headers)
                    else:
                        rec.note(port, f"http-{method.lower()}", f"{path} with empty body")
                    writer.write(b"HTTP/1.1 200 OK\r\nContent-Length: 0\r\n\r\n")
                    await writer.drain()
                    if headers.get("connection", "").lower() == "close":
                        break
                    first = b""
                    nxt = await reader.read(65536)
                    if not nxt:
                        break
                    first = nxt
            else:
                data = first
                while True:
                    # Flush whenever the buffer is a clean msgpack stream, so a long
                    # connection still shows progress.
                    try:
                        for o in _msgpack_stream(data):
                            rec.body(port, "raw-tcp msgpack", msgpack.packb(o))
                        data = b""
                    except Exception:  # noqa: BLE001
                        pass
                    chunk = await reader.read(1 << 20)
                    if not chunk:
                        break
                    data += chunk
                if data:
                    rec.body(port, "raw-tcp", data)
        except (ConnectionError, asyncio.IncompleteReadError) as e:
            rec.log(f"[{port}] connection dropped: {e!r}")
        finally:
            writer.close()

    server = await asyncio.start_server(handle, host, port)
    rec.log(f"[{port}] LISTEN mode: nothing else listens here; waiting for the game to connect")
    return server


# ---------------------------------------------------------------- CONNECT mode

async def connect(host: str, port: int, rec: Recorder, wait: float) -> None:
    # 1) Plain TCP: does the server push on its own?
    try:
        reader, writer = await asyncio.open_connection(host, port)
    except OSError as e:
        rec.note(port, "connect", f"cannot connect: {e!r}")
        return
    rec.log(f"[{port}] CONNECT mode: connected, waiting {wait:.0f} s for pushed data")
    try:
        first = await asyncio.wait_for(reader.read(65536), wait)
    except asyncio.TimeoutError:
        first = None
    if first:
        rec.note(port, "push", f"server pushes data unprompted (first {len(first)} B)")
        await _read_push_stream(reader, port, rec, first)
        writer.close()
        return
    writer.close()
    if first == b"":
        rec.note(port, "push", "server closed the plain connection without sending anything")
    else:
        rec.note(port, "push", f"silent for {wait:.0f} s on a plain connection")

    # 2) Websocket upgrade.
    if await _try_websocket(host, port, rec):
        return
    # 3) Plain HTTP GET, to learn what kind of server it is.
    await _try_http_get(host, port, rec)


async def _read_push_stream(reader, port, rec, first: bytes) -> None:
    if first.startswith(b"HTTP/"):
        rec.note(port, "push", "server speaks HTTP first: " + first.split(b"\r\n")[0].decode("latin-1"))
    data = first
    while True:
        try:
            objs = _msgpack_stream(data)
            for o in objs:
                rec.body(port, "push msgpack", msgpack.packb(o))
            data = b""
        except Exception:  # noqa: BLE001
            pass
        chunk = await reader.read(1 << 20)
        if not chunk:
            break
        data += chunk
    if data:
        rec.body(port, "push raw", data)


async def _try_websocket(host, port, rec) -> bool:
    for path in ("/", "/ws", "/feed"):
        try:
            reader, writer = await asyncio.wait_for(asyncio.open_connection(host, port), 3)
        except (OSError, asyncio.TimeoutError):
            return False
        key = base64.b64encode(os.urandom(16)).decode()
        writer.write((f"GET {path} HTTP/1.1\r\nHost: {host}:{port}\r\nUpgrade: websocket\r\n"
                      f"Connection: Upgrade\r\nSec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n").encode())
        await writer.drain()
        try:
            head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), 3)
        except (asyncio.TimeoutError, asyncio.IncompleteReadError, asyncio.LimitOverrunError, ConnectionError):
            head = b""
        status = head.split(b"\r\n")[0].decode("latin-1") if head else "(no reply)"
        if " 101 " not in status + " ":
            rec.note(port, "ws", f"upgrade on {path}: {status}")
            writer.close()
            continue
        rec.note(port, "ws", f"WEBSOCKET accepted on {path}; recording messages")

        async def on_payload(payload: bytes, channel: str):
            rec.body(port, channel, payload, path)
        try:
            await ws_read_frames(reader, writer, on_payload)
        except (asyncio.IncompleteReadError, ConnectionError):
            pass
        writer.close()
        rec.note(port, "ws", "websocket closed")
        return True
    return False


async def _try_http_get(host, port, rec) -> None:
    for path in ("/", "/notify/response"):
        try:
            reader, writer = await asyncio.wait_for(asyncio.open_connection(host, port), 3)
            writer.write(f"GET {path} HTTP/1.1\r\nHost: {host}:{port}\r\nConnection: close\r\n\r\n".encode())
            await writer.drain()
            msg = await asyncio.wait_for(read_http_message(reader), 5)
            writer.close()
        except (OSError, asyncio.TimeoutError, ValueError) as e:
            rec.note(port, "http-get", f"GET {path}: {e!r}")
            continue
        if msg is None:
            rec.note(port, "http-get", f"GET {path}: connection closed, no reply")
            continue
        start, headers, body = msg
        rec.note(port, "http-get", f"GET {path}: {start}  server={headers.get('server', '?')}"
                                    f"  content-type={headers.get('content-type', '?')}")
        if body:
            rec.body(port, "http-get-reply", body, path, headers)


# ---------------------------------------------------------------- dump folders

def scan_game_dir(game_dir: Path, rec: Recorder, since: float) -> None:
    """List *.msgpack files written since the probe started (CarrotJuicer-style dumps)."""
    if not game_dir.is_dir():
        rec.log(f"game dir not found: {game_dir}")
        return
    hits = []
    for p in game_dir.rglob("*.msgpack"):
        try:
            if p.stat().st_mtime >= since:
                hits.append(p)
        except OSError:
            continue
    if not hits:
        rec.note(0, "dump", f"no new *.msgpack files under {game_dir}")
        return
    folders = Counter(str(p.parent) for p in hits)
    for folder, n in folders.most_common():
        rec.note(0, "dump", f"{n} new msgpack file(s) in {folder}")
    newest = max(hits, key=lambda p: p.stat().st_mtime)
    rec.body(0, f"dump-file {newest.name}", newest.read_bytes(),
             "response" if newest.stem.endswith("R") else "request" if newest.stem.endswith("Q") else "")


# ---------------------------------------------------------------- summary

def summary(rec: Recorder, modes: dict[int, str]) -> str:
    lines = ["", "=" * 60, "PROBE SUMMARY", "=" * 60]
    for port, mode in modes.items():
        lines.append(f"port {port}: {mode}")
    bodies = [f for f in rec.findings if f.get("body")]
    lines.append(f"messages recorded: {len(bodies)} (career packets: {sum(f['career'] for f in bodies)})")
    shapes = Counter((f["port"], f["channel"], f["path"], f["desc"].split(",")[0]) for f in bodies)
    for (port, ch, path, enc), n in shapes.most_common():
        lines.append(f"  {n:4d} x port {port} {ch} {path or ''} [{enc}]")
    for f in (f for f in rec.findings if not f.get("body")):
        lines.append(f"  note: port {f['port']} {f['channel']}: {f['desc']}")
    lines.append("")
    career = [f for f in bodies if f["career"]]
    if career:
        f = career[0]
        if f["channel"].startswith("udp-carrotblender"):
            lines.append(f"=> CarrotBlender UDP on port {f['port']} decodes. Use:")
            lines.append("   py -m gm.serve --source carrotblender --save captures")
        elif f["channel"].startswith("http-post"):
            lines.append(f"=> The DLL POSTs to 127.0.0.1:{f['port']}{f['path']}. Use:")
            lines.append(f"   py -m gm.serve --source relay --relay-port {f['port']} --save captures")
        elif f["channel"].startswith("dump-file"):
            lines.append("=> The DLL dumps files. Use: py -m gm.serve --source dump <that folder>")
        else:
            lines.append(f"=> Career data arrives as '{f['channel']}' on port {f['port']}. "
                         "Send this summary and log.txt so a matching source can be added.")
    elif any(m.endswith("datagram(s)") or "datagram(s);" in m for m in modes.values()) and not bodies:
        lines.append("=> UDP datagrams arrived but none decoded. Send log.txt and the udp-* folder(s).")
    elif bodies:
        lines.append("=> Data arrived but no career keys were recognised. Play a training turn and run again,")
        lines.append("   or check the .json files next to log.txt.")
    else:
        lines.append("=> Nothing arrived. Check the DLL is loaded (Trackside menu on Insert / Hachimi config),")
        lines.append("   that UmaLauncher is closed, and that you clicked through at least one turn.")
    lines.append(f"Files: {rec.out}")
    return "\n".join(lines)


# ---------------------------------------------------------------- main

async def run(a) -> Recorder:
    started = time.time()
    rec = Recorder(a.out)
    owners = port_owners(set(a.port))
    udp_owners = port_owners(set(a.port), "UDP")
    modes: dict[int, str] = {}
    servers, tasks, udp = [], [], []
    loop = asyncio.get_running_loop()
    for port in a.port:
        try:
            transport, proto = await loop.create_datagram_endpoint(
                lambda port=port: UdpProbe(port, rec), local_addr=(a.host, port))
            udp.append((transport, proto))
            rec.log(f"[{port}] UDP: listening for CarrotBlender datagrams")
        except OSError as e:
            who = udp_owners.get(port, "another program")
            rec.log(f"[{port}] UDP: cannot bind ({e!r}); held by {who}. Close it (UmaLauncher?) and rerun.")
    for port in a.port:
        busy = await is_listening(a.host, port)
        if busy:
            who = owners.get(port, "unknown process")
            modes[port] = f"CONNECT (already listened on by {who})"
            if "umalauncher" in who.lower():
                rec.log(f"[{port}] WARNING: {who} owns this port. Close UmaLauncher and rerun, "
                        "or the game's DLL will talk to it instead of the probe.")
            tasks.append(asyncio.create_task(connect(a.host, port, rec, a.wait)))
        else:
            try:
                servers.append(await listen(a.host, port, rec))
                modes[port] = "LISTEN (port was free)"
            except OSError as e:
                modes[port] = f"failed to listen: {e!r}"
                rec.log(f"[{port}] cannot listen: {e!r}")
    if all(m.startswith("LISTEN") for m in modes.values()):
        rec.log("Nothing was listening. If the game is not running yet, stop (Ctrl+C), start the game first, "
                "then rerun; otherwise the game's DLL is a client and this LISTEN mode is right.")
    rec.log(f"recording to {rec.out}. Play a turn in the game; Ctrl+C to stop."
            + (f" Stops after {a.duration:.0f} s." if a.duration else ""))
    try:
        if a.duration:
            await asyncio.sleep(a.duration)
        else:
            while True:
                await asyncio.sleep(3600)
    except asyncio.CancelledError:
        pass
    finally:
        for t in tasks:
            t.cancel()
        for s in servers:
            s.close()
        for transport, proto in udp:
            transport.close()
            modes[f"{proto.port}/udp"] = (f"{proto.n} datagram(s); types {proto.decoder.counts}"
                                          if proto.n else "no datagrams")
        if a.game_dir:
            scan_game_dir(a.game_dir, rec, started)
        text = summary(rec, modes)
        print(text, flush=True)
        (rec.out / "summary.txt").write_text(text, encoding="utf-8")
        rec.close()
    return rec


def parse_args(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--port", type=int, action="append", help="port to probe (repeatable; default 17229 and 4693)")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--wait", type=float, default=8, help="CONNECT mode: seconds to wait for pushed data")
    ap.add_argument("--duration", type=float, default=0, help="stop after N seconds (default: until Ctrl+C)")
    ap.add_argument("--game-dir", type=Path, help="also look for *.msgpack dumps written here during the run")
    ap.add_argument("--out", type=Path, default=ROOT / "captures" / time.strftime("probe-%Y%m%d-%H%M%S"))
    a = ap.parse_args(argv)
    a.port = a.port or list(DEFAULT_PORTS)
    return a


def main(argv=None) -> None:
    a = parse_args(argv)
    try:
        asyncio.run(run(a))
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
