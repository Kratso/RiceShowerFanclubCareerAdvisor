"""State sources: one interface, four ways to get a `RunState`.

* `JsonReplay`     – hand-made state JSON (a file or a folder); emits on every change.
* `DumpDirWatcher` – a CarrotJuicer-style folder of `<n>R.msgpack` responses.
* `CarrotBlenderUdp` – CarrotBlender UDP datagrams (Steam Global, port 17229), decrypted and parsed.
* `Relay`          – HTTP listener on the companion-feed port (17229 on Global; old CarrotJuicer used 4693) that saves,
                     optionally forwards to UmaLauncher, and parses each response.

All sources are polled (`poll()` returns the events since the last call), so the
web server and the tests drive them the same way and no file-watching dependency
is needed. Packet sources run `gm.parse.parse_response`; while the parser is a
skeleton it may return None, which becomes a "skip" event instead of a crash.
"""
from __future__ import annotations

import copy
import json
import queue
import threading
import time
import urllib.request
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Callable, Iterator

from gm.events import EventTracker
from gm.races import RaceLog
from gm.io import state_from_dict
from gm.parse import parse_response
from gm.state import RunState

DEFAULT_RELAY_PORT = 17229   # Global companion feed (Trackside / CarrotBlender); CarrotJuicer JP used 4693
REQUEST_PREFIX = 170   # CarrotJuicer request dumps start with a 170-byte header (see tools/dump_keys.py)


def _err(e: Exception) -> str:
    return f"{type(e).__name__}: {e}" if str(e) else repr(e)


def _print(msg: str) -> None:
    print(msg, flush=True)


def load_msgpack(path: Path | None = None, raw: bytes | None = None, request: bool | None = None):
    """Decode a CarrotJuicer dump (file or bytes). Requests (`*Q`) skip the prefix."""
    import msgpack
    if raw is None:
        raw = Path(path).read_bytes()
        if request is None:
            request = Path(path).stem.endswith("Q")
    if request:
        raw = raw[REQUEST_PREFIX:]
    return msgpack.unpackb(raw, raw=False, strict_map_key=False)


@dataclass
class SourceEvent:
    kind: str                      # "state" | "finish" | "skip" | "error"
    origin: str                    # file name / "relay"
    state: RunState | None = None
    message: str = ""
    at: float = 0.0
    finish: dict | None = None     # kind "finish": gm.finish.parse_finish (the career's end screen)

    phase: str = ""
    veterans: list | None = None
    added_veterans: list | None = None
    lineage: tuple[int, int, int] | None = None  # trainee card and selected veteran IDs
    offers: list | None = None
    training: dict | None = None
    career_id: str = ""
    rentals: list | None = None
    agendas: list | None = None
    races: list | None = None
    lottery_remaining: int | None = None
    rank_score: int | None = None
    offer_state: RunState | None = None     # final build restored alongside a saved selection
    trials: list | None = None             # personal TT scores and standings, no replay or trainer IDs
    trial_view: str | None = None           # explicit menu or confirmed result, independent of career phase

    def __post_init__(self):
        if not self.at:
            self.at = time.time()


class StateSource:
    """Base class. Subclasses implement `poll()`; push-based ones also start/stop."""
    name = "source"
    interval = 0.25                # seconds between polls

    def start(self) -> None:
        pass

    def stop(self) -> None:
        pass

    def poll(self) -> list[SourceEvent]:
        raise NotImplementedError

    def describe(self) -> str:
        return self.name

    def events(self, stop: threading.Event | None = None) -> Iterator[SourceEvent]:
        """Blocking loop for scripts: yields every event until `stop` is set."""
        stop = stop or threading.Event()
        self.start()
        try:
            while not stop.is_set():
                yield from self.poll()
                stop.wait(self.interval)
        finally:
            self.stop()

    def states(self, stop: threading.Event | None = None) -> Iterator[RunState]:
        for ev in self.events(stop):
            if ev.state is not None:
                yield ev.state


def _signature(p: Path) -> tuple[int, int] | None:
    try:
        st = p.stat()
    except OSError:
        return None
    return st.st_mtime_ns, st.st_size


# ---------------------------------------------------------------- JSON replay

class JsonReplay(StateSource):
    """Watch one state JSON file, or every `*.json` in a folder.

    First poll emits the file (or the newest file in the folder); after that,
    any file whose mtime/size changes is re-read and emitted. A half-written or
    invalid file gives one "error" event and is retried on the next poll.
    """
    name = "json"

    def __init__(self, path: str | Path):
        self.path = Path(path)
        self._seen: dict[Path, tuple[int, int]] = {}
        self._failed: dict[Path, tuple[int, int]] = {}
        self._primed = False
        self._missing = False

    def describe(self) -> str:
        return f"json:{self.path}"

    def _files(self) -> list[Path]:
        if self.path.is_dir():
            return sorted(self.path.glob("*.json"), key=lambda p: (p.stat().st_mtime_ns, p.name))
        return [self.path] if self.path.exists() else []

    def poll(self) -> list[SourceEvent]:
        files = self._files()
        if not self.path.exists():
            if not self._missing:
                self._missing = True
                return [SourceEvent("error", str(self.path), message=f"not found: {self.path}")]
            return []
        self._missing = False
        if not self._primed:
            self._primed = True
            if self.path.is_dir() and files:
                # Remember everything, then only (re)emit the newest one.
                for p in files[:-1]:
                    sig = _signature(p)
                    if sig:
                        self._seen[p] = sig
                files = files[-1:]
        out = []
        for p in files:
            sig = _signature(p)
            if sig is None or self._seen.get(p) == sig:
                continue
            try:
                state = state_from_dict(json.loads(p.read_text(encoding="utf-8")))
            except Exception as e:      # noqa: BLE001 – report and retry, never crash the loop
                if self._failed.get(p) != sig:
                    self._failed[p] = sig
                    out.append(SourceEvent("error", p.name, message=_err(e)))
                continue
            self._seen[p] = sig
            self._failed.pop(p, None)
            out.append(SourceEvent("state", p.name, state))
        return out


# ---------------------------------------------------------------- packet parsing

# Milestone 5: an event's choice preview arrives as its own response (`choice_reward_array`
# only), right after the state that shows the event. The tracker re-emits that state with
# the exact outcomes. One per process: every packet source feeds parse_packet in order.
EVENTS = EventTracker()
RACES = RaceLog()          # turns raced this run (consecutive-race penalty)


def observe_choice(raw: bytes) -> None:
    """CarrotBlender saves bare msgpack, older request dumps have a header."""
    if b"choice_number" not in raw:
        return
    for header in (False, True):
        try:
            data = load_msgpack(raw=raw, request=header)
        except (ValueError, TypeError):
            continue
        if isinstance(data, dict):
            EVENTS.request(data)
            return


def race_result_state(body, last: RunState | None) -> RunState | None:
    """Milestone 6: a response with a race replay (result / continue screen) shows the last
    parsed state with the trainee's finish, for the continue advice."""
    from gm.racelist import race_result
    if last is None or not isinstance(body, dict):
        return None
    res = race_result(body)
    if res is None:
        return None
    st = copy.copy(last)
    st.race_result, st.stat_model = res, None
    return st


def parse_packet(data, origin: str, tracker: EventTracker | None = None) -> SourceEvent:
    event = _parse_career(data, origin, tracker)
    body = data.get("data", data) if isinstance(data, dict) else None
    if isinstance(body, dict):
        additions = body.get("add_trained_chara_array")
        if isinstance(additions, list):
            event.added_veterans = additions
        reserved = body.get("reserved_race_info")
        if isinstance(reserved, dict) and isinstance(reserved.get("reserved_race_array"), list):
            event.agendas = reserved["reserved_race_array"]
        from gm.race_watch import extract
        event.races = extract(body) or None
        if ("team_stadium_id" in body or "border_line" in body or "total_score_info" in body
                or body.get("race_result_array")):
            from gm.trial_history import extract_history, trial_view
            records = extract_history(data)
            event.trials = records or None
            event.trial_view = trial_view(body, records)
        auto = body.get("progress_info") or body.get("idle_single_mode_load_info") or {}
        context = body.get("single_mode_start_common") or body.get("end_info") or auto or body
        info = (context.get("chara_info") or context.get("single_mode_chara_light")) if isinstance(context, dict) else None
        if isinstance(auto, dict) and auto.get("start_time") and auto.get("end_time"):
            from datetime import datetime, timezone
            info = auto.get("chara_info") or auto.get("single_mode_chara_light")
            if isinstance(info, dict) and info.get("card_id"):
                try:
                    start, end = [datetime.strptime(auto[key], "%Y-%m-%d %H:%M:%S").replace(
                        tzinfo=timezone.utc).timestamp() for key in ("start_time", "end_time")]
                    if end > start:
                        event.training = dict(card=info["card_id"], start=start, end=end)
                except (ValueError, TypeError, OverflowError):
                    pass
        if isinstance(info, dict) and info.get("single_mode_chara_id"):
            event.career_id = str(info["single_mode_chara_id"])
        if isinstance(info, dict) and all(info.get(k) for k in ("card_id", "succession_trained_chara_id_1",
                                                               "succession_trained_chara_id_2")):
            event.lineage = (info.get("card_id"), info.get("succession_trained_chara_id_1"),
                             info.get("succession_trained_chara_id_2"))
        if event.training:
            event.phase = "training"
            event.veterans = body.get("trained_chara")
            return event
        selection = body.get("single_mode_factor_select_common") or body.get("single_mode_factor_lottery_common")
        if isinstance(selection, dict) and selection.get("factor_select_info_array"):
            event.phase = "selection"
            event.offers = selection["factor_select_info_array"]
            remaining = selection.get("lottery_remain_num")
            score = selection.get("rank_score")
            if type(remaining) is int and remaining >= 0:
                event.lottery_remaining = remaining
            if type(score) is int and score > 0:
                event.rank_score = score
            return event
        finish = body.get("single_mode_finish_common")
        if isinstance(finish, dict):
            event.phase = "idle"
            event.veterans = finish.get("trained_chara")
        elif "friend_support_card_data" in body and "succession_trained_chara_data" in body:
            event.phase = "setup"
            pool = body.get("succession_trained_chara_data")
            if isinstance(pool, dict):
                event.rentals = pool.get("succession_trained_chara_array") or []
        elif any(k in body for k in ("single_mode_start_common", "single_mode_factor_select_common",
                                     "single_mode_factor_lottery_common", "progress_info", "end_info")):
            event.phase = "career"
        elif "trained_chara" in body and "user_info" in body:
            event.veterans = body["trained_chara"]
            auto = body.get("idle_single_mode_load_info") or {}
            active = body.get("single_mode_chara_light") or auto.get("single_mode_chara_light")
            event.phase = "career" if active else "idle"
    return event


def _parse_career(data, origin, tracker):
    tracker = tracker or EVENTS
    try:
        if isinstance(data, dict) and isinstance(data.get("data"), dict) and "single_mode_finish_common" in data["data"]:
            from gm.finish import parse_finish
            fin = parse_finish(data)
            if fin is not None:
                return SourceEvent("finish", origin, message=f"career finished: {fin['name']} {fin['grade']}", finish=fin)
        # Independent training sends the pre-purchase trainee inside end_info.
        # There is no training board and all ending rewards are already paid.
        body = data.get("data", data) if isinstance(data, dict) else None
        end = body.get("end_info") if isinstance(body, dict) else None
        if isinstance(end, dict) and isinstance(end.get("chara_info"), dict) and end["chara_info"] and not body.get("chara_info"):
            data = {**end, "home_info": end.get("home_info") or {}}
            RACES.complete_independent_training()
        RACES.feed(data)
        state = parse_response(data) if isinstance(data, dict) else None
        if state is not None:
            RACES.apply(state)
        if state is None and isinstance(data, dict):
            state = tracker.preview(data.get("data", data))
            if state is not None:
                return SourceEvent("state", origin, state, message="event preview")
            state = race_result_state(data.get("data", data), tracker.last)
            if state is not None:
                return SourceEvent("state", origin, state, message="race result")
        elif state is not None:
            tracker.state(state)
    except Exception as e:              # noqa: BLE001 – skeleton parser: never crash the loop
        return SourceEvent("error", origin, message=f"parse_response failed: {_err(e)}")
    if state is None:
        return SourceEvent("skip", origin, message="parser returned None (not a career packet, or parser not ready)")
    return SourceEvent("state", origin, state)


class DumpDirWatcher(StateSource):
    """Poll a folder for new `*R.msgpack` responses and parse each one.

    On the first poll only the newest existing response is parsed (the current
    turn); later polls handle every new file in mtime order.
    """
    name = "dump"

    def __init__(self, folder: str | Path, backlog: int = 1):
        self.folder = Path(folder)
        self.backlog = backlog
        self._seen: set[str] = set()
        self._primed = False
        self._retries: dict[str, int] = {}

    def describe(self) -> str:
        return f"dump:{self.folder}"

    def _packets(self) -> list[Path]:
        if not self.folder.is_dir():
            return []
        files = []
        for p in self.folder.glob("*[RQ].msgpack"):
            sig = _signature(p)
            if sig:
                files.append((sig[0], p.name, p))
        return [p for _, _, p in sorted(files)]

    def poll(self) -> list[SourceEvent]:
        files = self._packets()
        if not self._primed:
            self._primed = True
            responses = [i for i, p in enumerate(files) if p.stem.endswith("R")]
            start = responses[-min(self.backlog, len(responses))] if responses and self.backlog else len(files)
            self._seen.update(p.name for p in files[:start])
        out = []
        for p in files:
            if p.name in self._seen:
                continue
            try:
                if p.stem.endswith("Q"):
                    observe_choice(p.read_bytes())
                    self._seen.add(p.name)
                    continue
                data = load_msgpack(p)
            except Exception as e:      # noqa: BLE001 – maybe still being written; retry a few times
                n = self._retries[p.name] = self._retries.get(p.name, 0) + 1
                if n >= 4:
                    self._seen.add(p.name)
                    out.append(SourceEvent("error", p.name, message=f"cannot decode: {_err(e)}"))
                continue
            self._seen.add(p.name)
            self._retries.pop(p.name, None)
            out.append(parse_packet(data, p.name))
        return out


# ---------------------------------------------------------------- HTTP relay

class Relay(StateSource):
    """Listen where CarrotJuicer/CarrotBlender POSTs packets (default 127.0.0.1:17229).

    Every body is optionally saved as `<ns><R|Q>.msgpack` (same names as a dump
    folder, so `tools/dump_keys.py` works on it) and forwarded to UmaLauncher;
    responses are decoded and parsed into states.
    """
    name = "relay"

    def __init__(self, port: int = DEFAULT_RELAY_PORT, forward: str | None = None, save: str | Path | None = None,
                 host: str = "127.0.0.1", on_log: Callable[[str], None] | None = _print):
        self.host, self.port, self.forward = host, port, forward
        self.save = Path(save) if save else None
        self.on_log = on_log
        self._q: queue.Queue[SourceEvent] = queue.Queue()
        self._server: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None

    def describe(self) -> str:
        fwd = f" -> {self.forward}" if self.forward else ""
        return f"relay:{self.host}:{self.port}{fwd}"

    def _log(self, msg: str) -> None:
        if self.on_log:
            self.on_log(msg)

    def handle_body(self, path: str, body: bytes) -> None:
        """Save, forward and parse one POST body (also callable directly in tests)."""
        is_response = path.rstrip("/").endswith("response")
        kind = "R" if is_response else "Q"
        name = f"{time.time_ns()}{kind}.msgpack"
        if self.save:
            self.save.mkdir(parents=True, exist_ok=True)
            (self.save / name).write_bytes(body)
        if self.forward:
            try:
                urllib.request.urlopen(urllib.request.Request(self.forward + path, data=body, method="POST"), timeout=2)
            except OSError as e:
                self._log(f"forward failed: {e}")
        if not is_response:
            observe_choice(body)
            return
        try:
            data = load_msgpack(raw=body, request=False)
        except Exception as e:          # noqa: BLE001
            self._q.put(SourceEvent("error", name, message=f"cannot decode: {_err(e)}"))
            return
        self._q.put(parse_packet(data, name))

    def _handler(self):
        relay = self

        class H(BaseHTTPRequestHandler):
            def do_POST(self):
                body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
                try:
                    relay.handle_body(self.path, body)
                finally:
                    self.send_response(200)
                    self.end_headers()

            def log_message(self, fmt, *args):
                relay._log(fmt % args)
        return H

    def start(self) -> None:
        if self._server:
            return
        self._server = ThreadingHTTPServer((self.host, self.port), self._handler())
        self._thread = threading.Thread(target=self._server.serve_forever, name="relay", daemon=True)
        self._thread.start()
        self._log(f"relay listening on {self.host}:{self.port}"
                  + (f", saving to {self.save}" if self.save else "")
                  + (f", forwarding to {self.forward}" if self.forward else ""))

    def stop(self) -> None:
        if self._server:
            self._server.shutdown()
            self._server.server_close()
            self._server = None

    def poll(self) -> list[SourceEvent]:
        out = []
        while True:
            try:
                out.append(self._q.get_nowait())
            except queue.Empty:
                return out

    def serve_forever(self) -> None:
        """Run only the relay (no panel), as `tools/relay.py` does."""
        _serve_forever(self)


def _serve_forever(src) -> None:
    """Run a push source on its own (no panel), logging every event until Ctrl+C."""
    src.start()
    try:
        while src._thread and src._thread.is_alive():
            src._thread.join(0.5)
            for ev in src.poll():
                if ev.kind != "state":
                    src._log(f"{ev.origin}: {ev.kind} {ev.message}")
                else:
                    src._log(f"{ev.origin}: state turn {ev.state.turn}")
    except KeyboardInterrupt:
        pass
    finally:
        src.stop()


# ---------------------------------------------------------------- CarrotBlender UDP (Steam Global)

class CarrotBlenderUdp(StateSource):
    """Receive CarrotBlender's UDP datagrams (default 127.0.0.1:17229), decode, parse.

    Decoded responses/requests are optionally saved as `<ns>R.msgpack` / `<ns>Q.msgpack`
    (plain msgpack, so `tools/dump_keys.py` reads them). `forward_udp` re-sends every raw
    datagram to another local port, so UmaLauncher can keep running on e.g. 17230.
    """
    name = "carrotblender"

    def __init__(self, port: int = DEFAULT_RELAY_PORT, save: str | Path | None = None,
                 forward_udp: int | None = None, host: str = "127.0.0.1",
                 on_log: Callable[[str], None] | None = _print):
        from capture.carrotblender import Decoder
        self.host, self.port, self.forward_udp = host, port, forward_udp
        self.save = Path(save) if save else None
        self.on_log = on_log
        self.decoder = Decoder()
        self.last_response = 0.0
        self._q: queue.Queue[SourceEvent] = queue.Queue()
        self._sock = None
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()

    def describe(self) -> str:
        fwd = f" -> udp:{self.forward_udp}" if self.forward_udp else ""
        return f"carrotblender:udp:{self.host}:{self.port}{fwd}"

    def _log(self, msg: str) -> None:
        if self.on_log:
            self.on_log(msg)

    def handle_datagram(self, dgram: bytes) -> None:
        """Decode one datagram (also callable directly in tests)."""
        import msgpack
        if self.forward_udp and self._sock is not None:
            try:
                self._sock.sendto(dgram, (self.host, self.forward_udp))
            except OSError as e:
                self._log(f"forward failed: {e}")
        for m in self.decoder.feed(dgram):
            name = f"{time.time_ns()}{'R' if m.kind == 'response' else 'Q'}.msgpack"
            if m.kind == "pending":
                continue                    # waiting for its key/iv datagrams
            if m.kind == "error":
                self._q.put(SourceEvent("error", "carrotblender", message=m.note))
                continue
            if self.save:
                self.save.mkdir(parents=True, exist_ok=True)
                (self.save / name).write_bytes(msgpack.packb(m.data, use_bin_type=True))
            if m.kind == "response":
                self.last_response = time.monotonic()
                self._q.put(parse_packet(m.data, name))
            elif m.kind == "request":
                EVENTS.request(m.data)

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                dgram, _ = self._sock.recvfrom(65535)
            except TimeoutError:
                continue
            except OSError:
                if self._stop.is_set():
                    return
                continue
            try:
                self.handle_datagram(dgram)
            except Exception as e:      # noqa: BLE001 – never let one bad datagram kill the thread
                self._q.put(SourceEvent("error", "carrotblender", message=_err(e)))

    def start(self) -> None:
        import socket
        if self._sock:
            return
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 8 * 1024 * 1024)
            sock.bind((self.host, self.port))
            sock.settimeout(0.5)
        except OSError:
            sock.close()
            raise
        self._sock = sock
        self.port = self._sock.getsockname()[1]
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="carrotblender", daemon=True)
        self._thread.start()
        self._log(f"carrotblender: listening on udp {self.host}:{self.port}"
                  + (f", saving to {self.save}" if self.save else "")
                  + (f", forwarding to udp:{self.forward_udp}" if self.forward_udp else ""))

    def stop(self) -> None:
        self._stop.set()
        if self._sock:
            self._sock.close()
            self._sock = None

    def poll(self) -> list[SourceEvent]:
        out = []
        while True:
            try:
                out.append(self._q.get_nowait())
            except queue.Empty:
                return out

    def serve_forever(self) -> None:
        _serve_forever(self)
