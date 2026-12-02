"""FastAPI app: polls a `StateSource`, runs the advisor, pushes JSON to every open page.

Messages on `/ws` (server -> client), all JSON:
    {"type": "advice", "data": <gm.serialize.advice_to_dict>, "meta": {...}}
    {"type": "status", "meta": {...}}     # skipped/broken input, no new advice
A new client first gets the latest advice (if any) and the latest status.
`config.yaml` is re-read on every new state, so tuning shows up on the next turn
(or the next save of the state file).
"""
from __future__ import annotations

import asyncio
import contextlib
import time
from pathlib import Path

from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse

from capture.source import SourceEvent, StateSource
from gm.evaluate import advise
from gm.io import ROOT, load_config
from gm.serialize import advice_to_dict

INDEX = Path(__file__).resolve().parent / "index.html"


class Hub:
    def __init__(self, source: StateSource, config_path: str | Path | None):
        self.source = source
        self.config_path = Path(config_path) if config_path else ROOT / "config.yaml"
        self.cfg: dict | None = None
        self.latest: dict | None = None        # last "advice" message
        self.status: dict = self._status("waiting", "waiting for the first state")
        self.clients: set[WebSocket] = set()
        self.count = 0

    def _status(self, level: str, message: str, origin: str = "") -> dict:
        return {"type": "status", "meta": {"level": level, "message": message, "origin": origin,
                                           "source": self.source.describe(), "at": time.time()}}

    def _load_cfg(self) -> str | None:
        try:
            self.cfg = load_config(self.config_path)
            return None
        except Exception as e:      # noqa: BLE001 – keep the last good config
            if self.cfg is None:
                raise
            return f"config.yaml not reloaded ({type(e).__name__}: {e}); using the previous one"

    def handle(self, ev: SourceEvent) -> list[dict]:
        """Turn one source event into the messages to broadcast."""
        if ev.kind != "state":
            self.status = self._status("error" if ev.kind == "error" else "skip", ev.message, ev.origin)
            return [self.status]
        warn = self._load_cfg()
        try:
            data = advice_to_dict(ev.state, advise(ev.state, self.cfg), self.cfg)
        except Exception as e:      # noqa: BLE001 – a bad hand-made state must not kill the server
            self.status = self._status("error", f"advise failed: {type(e).__name__}: {e}", ev.origin)
            return [self.status]
        self.count += 1
        self.latest = {"type": "advice", "data": data,
                       "meta": {"origin": ev.origin, "source": self.source.describe(), "at": ev.at,
                                "seq": self.count, "config": str(self.config_path), "warning": warn}}
        self.status = self._status("warn" if warn else "ok", warn or f"turn {ev.state.turn} from {ev.origin}", ev.origin)
        return [self.latest, self.status]

    async def broadcast(self, msgs: list[dict]) -> None:
        for ws in list(self.clients):
            try:
                for m in msgs:
                    await ws.send_json(m)
            except Exception:       # noqa: BLE001 – client went away
                self.clients.discard(ws)

    async def process(self, events: list[SourceEvent]) -> None:
        for ev in events:
            await self.broadcast(self.handle(ev))

    async def pump(self) -> None:
        while True:
            try:
                events = await asyncio.to_thread(self.source.poll)
            except Exception as e:  # noqa: BLE001
                events = [SourceEvent("error", self.source.describe(), message=f"poll failed: {e}")]
            await self.process(events)
            await asyncio.sleep(self.source.interval)

    def snapshot(self) -> list[dict]:
        return ([self.latest] if self.latest else []) + [self.status]


def create_app(source: StateSource, config_path: str | Path | None = None) -> FastAPI:
    hub = Hub(source, config_path)
    hub._load_cfg()   # fail fast on a broken config at startup

    @contextlib.asynccontextmanager
    async def lifespan(app: FastAPI):
        await asyncio.to_thread(source.start)
        await hub.process(await asyncio.to_thread(source.poll))   # snapshot ready before the first client
        task = asyncio.create_task(hub.pump())
        try:
            yield
        finally:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
            await asyncio.to_thread(source.stop)

    app = FastAPI(title="gm-advisor", lifespan=lifespan)
    app.state.hub = hub

    @app.get("/")
    async def index():
        return FileResponse(INDEX, headers={"Cache-Control": "no-store"})

    @app.get("/api/latest")
    async def latest():
        return JSONResponse({"advice": hub.latest, "status": hub.status})

    @app.websocket("/ws")
    async def ws(websocket: WebSocket):
        await websocket.accept()
        hub.clients.add(websocket)
        try:
            for m in hub.snapshot():
                await websocket.send_json(m)
            while True:                     # keep the socket open; clients only ping
                await websocket.receive_text()
        except WebSocketDisconnect:
            pass
        finally:
            hub.clients.discard(websocket)

    return app
