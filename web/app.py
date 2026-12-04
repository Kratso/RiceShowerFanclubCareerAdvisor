"""FastAPI app: polls a `StateSource`, runs the advisor, pushes JSON to every open page.

Messages on `/ws` (server -> client), all JSON:
    {"type": "advice", "data": <gm.serialize.advice_to_dict>, "meta": {...}}
    {"type": "status", "meta": {...}}     # skipped/broken input, no new advice
A new client first gets the latest advice (if any) and the latest status.
`config.yaml` is re-read on every new state, so tuning shows up on the next turn
(or the next save of the state file).

`POST /api/targets` (Milestone 4) saves a target override for the current run (or a
default for its character, `"scope": "character"`), or clears it (`"reset": true`), then
re-scores the latest state and pushes the new advice to every page.

`GET /report/<file>` (Milestone 9) serves the run reports `tools/report.py` writes to
runs/report/ (`/report/` = the index, `/report/last.html` = the most recent career).
"""
from __future__ import annotations

import asyncio
import contextlib
import re
import time
from pathlib import Path

from fastapi import Body, FastAPI, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse

from capture.source import SourceEvent, StateSource
from gm.evaluate import advise
from gm.io import ROOT, load_config
from gm.serialize import advice_to_dict
from gm.state import DISTANCES, STATS, STYLES, RunState
from gm.targets import GOAL_KINDS, TargetStore, default_store, event_variants, pvp_events, run_key

INDEX = Path(__file__).resolve().parent / "index.html"
REPORTS = ROOT / "runs" / "report"
REPORT_FILE = re.compile(r"[\w.-]+\.(html|md)")


class Hub:
    def __init__(self, source: StateSource, config_path: str | Path | None,
                 store_path: str | Path | None = None):
        self.source = source
        self.config_path = Path(config_path) if config_path else ROOT / "config.yaml"
        self.store_path = Path(store_path) if store_path else None
        self.cfg: dict | None = None
        self.last_state: RunState | None = None
        self.last_origin = ""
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
        self.last_state, self.last_origin = ev.state, ev.origin
        try:
            data = advice_to_dict(ev.state, advise(ev.state, self.cfg, self.store()), self.cfg)
        except Exception as e:      # noqa: BLE001 – a bad hand-made state must not kill the server
            self.status = self._status("error", f"advise failed: {type(e).__name__}: {e}", ev.origin)
            return [self.status]
        self.count += 1
        self.latest = {"type": "advice", "data": data,
                       "meta": {"origin": ev.origin, "source": self.source.describe(), "at": ev.at,
                                "seq": self.count, "config": str(self.config_path), "warning": warn}}
        self.status = self._status("warn" if warn else "ok", warn or f"turn {ev.state.turn} from {ev.origin}", ev.origin)
        return [self.latest, self.status]

    def store(self) -> TargetStore:
        return TargetStore(self.store_path) if self.store_path else default_store(self.cfg or {})

    def rescore(self) -> list[dict]:
        """Re-run the advisor on the latest state (after a target edit)."""
        if self.last_state is None:
            return []
        return self.handle(SourceEvent("state", self.last_origin or "targets", state=self.last_state))

    def save_targets(self, body: dict) -> tuple[int, dict]:
        """Validate and store a target edit. Returns (HTTP status, response body)."""
        if self.last_state is None:
            return 409, {"ok": False, "error": "no run state yet"}
        if self.cfg is None:
            self._load_cfg()
        state, store = self.last_state, self.store()
        scope = body.get("scope", "run")
        if scope not in ("run", "character"):
            return 400, {"ok": False, "error": "scope must be 'run' or 'character'"}
        if scope == "character" and not state.chara_id:
            return 400, {"ok": False, "error": "this state has no character id"}
        goal = body.get("goal")
        if goal is not None:
            if not isinstance(goal, dict):
                return 400, {"ok": False, "error": "goal must be an object"}
            events = pvp_events(self.cfg)
            allowed = {"type": GOAL_KINDS, "distance": DISTANCES, "style": STYLES, "event": (None, "", *events)}
            for k, v in goal.items():
                if k == "variant":
                    ev = events.get(goal.get("event") or "")
                    if v and (not ev or v not in event_variants(ev)):
                        return 400, {"ok": False, "error": f"bad variant {v!r}"}
                    continue
                if k not in allowed or v not in allowed[k]:
                    return 400, {"ok": False, "error": f"bad goal {k}={v!r}"}
        old = (store.run(run_key(state)) if scope == "run" else store.character(state.chara_id)) or {}
        if body.get("reset"):
            entry = None
        elif goal is not None and not any(k in body for k in ("build", "stats", "sp")):
            entry = {**old, "goal": goal}           # the run-setup picker: keep the rest of the entry
        else:
            build = body.get("build")
            if build is not None and build not in (self.cfg.get("builds") or {}):
                return 400, {"ok": False, "error": f"unknown build {build!r}"}
            entry = {"build": build} if build else {}
            stats = body.get("stats") or {}
            if not isinstance(stats, dict):
                return 400, {"ok": False, "error": "stats must be an object"}
            clean = {}
            for k, v in stats.items():
                if k not in STATS:
                    return 400, {"ok": False, "error": f"unknown stat {k!r}"}
                try:
                    clean[k] = int(v)
                except (TypeError, ValueError):
                    return 400, {"ok": False, "error": f"{k} must be a number"}
                if not 0 <= clean[k] <= 2000:
                    return 400, {"ok": False, "error": f"{k} out of range 0..2000"}
            if clean:
                entry["stats"] = clean
            if body.get("sp") is not None:
                try:
                    entry["sp"] = max(0, min(int(body["sp"]), 9999))
                except (TypeError, ValueError):
                    return 400, {"ok": False, "error": "sp must be a number"}
            if goal is not None or old.get("goal"):
                entry["goal"] = goal if goal is not None else old["goal"]
            entry["saved_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
            if state.start_time:
                entry["start_time"] = state.start_time
            if state.chara_name:
                entry["chara_name"] = state.chara_name
        if scope == "run":
            store.set_run(run_key(state), entry)
        else:
            store.set_character(state.chara_id, entry)
        return 200, {"ok": True, "scope": scope, "run_key": run_key(state), "entry": entry}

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


def create_app(source: StateSource, config_path: str | Path | None = None,
               store_path: str | Path | None = None) -> FastAPI:
    """`store_path`: target overrides JSON (default: config `targets.store`, runs/targets.json)."""
    hub = Hub(source, config_path, store_path)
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
    app.state.reports = REPORTS

    @app.get("/")
    async def index():
        return FileResponse(INDEX, headers={"Cache-Control": "no-store"})

    @app.get("/api/latest")
    async def latest():
        return JSONResponse({"advice": hub.latest, "status": hub.status})

    @app.post("/api/targets")
    async def post_targets(body: dict = Body(...)):
        code, resp = hub.save_targets(body)
        if code == 200:
            await hub.broadcast(hub.rescore())
            data = (hub.latest or {}).get("data") or {}
            resp["targets"] = data.get("targets")
            resp["stats"] = data.get("stats")
        return JSONResponse(resp, status_code=code)

    @app.get("/report/{name}")
    @app.get("/report/", include_in_schema=False)
    async def run_report(name: str = "index.html"):
        p = app.state.reports / name
        if not REPORT_FILE.fullmatch(name) or not p.is_file():
            return HTMLResponse("<p>No run report yet. Write one with <code>py tools/report.py captures</code> "
                                "(it goes to runs/report/).</p>", status_code=404)
        return FileResponse(p, headers={"Cache-Control": "no-store"})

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
