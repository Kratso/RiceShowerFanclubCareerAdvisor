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

`POST /api/skills` accepts the current run and sequence with required and excluded skill
ids. Only the purchase lists and their projections change. The automatic advice stays cached.

`GET /report/<file>` (Milestone 9) serves the run reports `tools/report.py` writes to
runs/report/ (`/report/` = the index, `/report/last.html` = the most recent career).
`/reports` is a page of its own for browsing them: `GET /api/reports` lists the careers,
`POST /api/reports/build` rewrites them in the background from the capture folder.
"""
from __future__ import annotations

import asyncio
import contextlib
import re
import sqlite3
import subprocess
import sys
import threading
import time
from dataclasses import replace
from pathlib import Path

from fastapi import Body, FastAPI, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response

from capture.source import SourceEvent, StateSource
from gm.evaluate import advise
from gm.io import ROOT, load_config
from gm.sparks import SparkStore, read_json, write_json
from gm import retention, skills
from gm.career import CareerSetup, planner_data
from gm.live_setup import LiveSetup, read_probe, restore_roster, skill_selection, BAD
from gm.inspiration import inspiration_panel
from gm.mechanics import Color, FragType
from gm import viability
from gm.serialize import MOOD_LABELS, advice_to_dict, final_dict, rating_dict, skills_dict
from gm.state import DISTANCES, STATS, STYLES, RunState
from gm.training_alert import TrainingAlerts
from gm.trial_history import TrialHistory
from gm.targets import GOAL_KINDS, TargetStore, default_store, event_variants, pvp_events, run_key

INDEX = Path(__file__).resolve().parent / "index.html"
RANK_ICONS = Path(__file__).resolve().parent / "img" / "rank"    # <grade>.png, "+" written "p" (SSp.png, UG3.png)
RANK_ICON_FILE = re.compile(r"[A-Za-z0-9]{1,6}\.png")
GM_ICONS = INDEX.parent / "img" / "grandmasters"
GM_ICON_FILES = {f"{kind}-{c.value}.{ext}" for c in Color
                 for kind, ext in (("goddess", "webp"), ("wisdom", "png"))} | {
    f"{kind}-{c.value}-{t.value}.{ext}" for c in Color for t in FragType
    for kind, ext in (("fragment", "webp"), ("crystal", "png"))
}
REPORTS_PAGE = Path(__file__).resolve().parent / "reports.html"
CAREER_FILE = re.compile(r"career-(\d+)-(\d+)\.md")
REPORTS = ROOT / "runs" / "report"
FEEDBACK = ROOT / "runs" / "feedback"     # per-career decision logs (JSON) for testers to send back
REPORT_FILE = re.compile(r"[\w.-]+\.(html|md)")


class Hub:
    def __init__(self, source: StateSource, config_path: str | Path | None,
                 store_path: str | Path | None = None):
        self.source = source
        self.races = []
        self.race_revision = ""
        self.trials = TrialHistory()
        self.trial_revision = 0
        self.trial_view = None
        self.trial_signal = 0
        self.config_path = Path(config_path) if config_path else ROOT / "config.yaml"
        self.store_path = Path(store_path) if store_path else None
        self.advisor_path = self.config_path.parent / "runs" / (self.config_path.name + ".advisor")
        self.advisor = "stable"
        with contextlib.suppress(OSError, UnicodeError):
            if self.advisor_path.read_text(encoding="utf-8").strip() == "experimental":
                self.advisor = "experimental"
        self.cfg: dict | None = None
        self.last_state: RunState | None = None
        self.automatic = None            # unedited advice for this board, including the original buy lists
        self.last_origin = ""
        self.latest: dict | None = None        # last "advice" message
        self.phase = "idle"
        self.skill_selection = False
        self.sparks = None
        self.planner = None
        self.lineage = None
        self.offers = None
        self.reroll = self.state_lineage = None
        self.offer_seq = 0
        self.training = None
        self.alerts = TrainingAlerts(self.advisor_path.with_suffix(".training-alert.json"), getattr(source, "name", ""))
        self.status: dict = self._status("waiting", "waiting for the first state")
        self.clients: set[WebSocket] = set()
        self.count = 0
        self.finish: dict | None = None        # the end-of-career screen (gm.finish), until the next run starts
        self.on_finish = None                  # callback(run_id): write that career's report and decision log
        self.on_idle = None

    def _status(self, level: str, message: str, origin: str = "") -> dict:
        if self.phase != "career":
            self.skill_selection = False
        return {"type": "status", "meta": {"phase": self.phase, "setup_seq": self.planner.seq if self.planner else 0, "training": self.training, "offer_seq": self.offer_seq, "advisor": self.advisor, "level": level, "message": message, "origin": origin,
                                           "skill_selection": self.skill_selection,
                                           "trial_view": self.trial_view, "trial_signal": self.trial_signal,
                                           "source": self.source.describe(), "at": time.time()}}

    def _load_cfg(self) -> str | None:
        try:
            self.cfg = load_config(self.config_path)
            self.cfg["advisor"] = self.advisor
            return None
        except Exception as e:      # noqa: BLE001 – keep the last good config
            if self.cfg is None:
                raise
            return f"config.yaml not reloaded ({type(e).__name__}: {e}); using the previous one"

    def handle(self, ev: SourceEvent) -> list[dict]:
        """Turn one source event into the messages to broadcast."""
        if ev.trials:
            stamp = ev.origin.removesuffix("R.msgpack")
            at = int(stamp) if stamp.isdigit() and len(stamp) <= 20 else int(ev.at * 1_000_000_000)
            self.trials.observe(ev.trials, at)
        if ev.trials or ev.trial_view:
            self.trial_revision += 1
        if ev.trial_view:
            self.trial_view = ev.trial_view
            self.trial_signal += 1
        elif ev.phase or ev.kind in ("state", "finish") or (ev.races and not ev.trials):
            self.trial_view = None
        if ev.races:
            self.races = ev.races
            self.race_revision = str(time.time_ns())
        if self.planner:
            try:
                self.planner.observe(ev, self.store())
            except OSError as exc:
                self.status = self._status("error", f"Could not save career setup: {exc}", ev.origin)
                return [self.status]
        if ev.lineage:
            self.lineage = ev.lineage
        elif ev.state and self.last_state and (
                run_key(ev.state) != run_key(self.last_state) or ev.state.start_time != self.last_state.start_time):
            self.lineage = None
        if ev.training:
            if not ev.lineage and self.training and self.training["start"] != ev.training["start"]:
                self.lineage = None
            self.phase = "training"
            self.reroll = None
            self.offers = self.latest = self.finish = self.last_state = None
            card = ev.training["card"]
            cards = self.sparks.catalog.get("cards", {}) if self.sparks else {}
            name = cards.get(card) or cards.get(str(card)) or f"Trainee {card}"
            self.training = dict(ev.training, name=name)
            if self.alerts.available:
                self.training["notify"] = self.alerts.enabled
            if self.planner:
                self.training["plan"] = self.planner.context(self.store(), self.cfg)
            self.status = self._status("ok", "Independent training", ev.origin)
            return [self.status]
        if ev.offers or ev.phase or ev.kind in ("finish", "state"):
            self.training = None
        if ev.offers:
            # A lottery response repeats the previous rolls but omits rank_score.
            # Never carry a build across careers or a different selection.
            state = ev.offer_state or (self.last_state if self.state_lineage == self.lineage else None)
            score = ev.rank_score
            if (self.offers and self.offers[0] == self.lineage and self.reroll
                    and all(o in ev.offers for o in self.offers[1])):
                state = self.reroll["state"]
                score = score or self.reroll["score"]
            if ev.career_id and state and state.run_id != ev.career_id:
                state = None
            self.reroll = dict(remaining=ev.lottery_remaining, score=score,
                               state=state if ev.lottery_remaining else None)
            self.phase = "selection"
            self.last_state = self.latest = self.finish = None
            self.offers = (self.lineage, ev.offers)
            self.offer_seq += 1
            self.status = self._status("ok", "Comparing spark choices", ev.origin)
            return [self.status]
        if ev.phase or ev.kind in ("finish", "state"):
            self.offers = self.reroll = None
            self.phase = ev.phase or ("idle" if ev.kind == "finish" else "career")
            if self.phase != "career":
                self.lineage = None
                self.last_state = self.latest = None
                if ev.kind != "finish":
                    self.finish = None
        if ev.kind == "finish" and ev.finish:
            return self.handle_finish(ev)
        if ev.phase == "setup":
            self.status = self._status("ok", "Career setup · choose a goal and preset", ev.origin)
            return [self.status]
        if ev.kind != "state":
            if ev.trial_view:
                self.status = self._status("ok", "Team Trials", ev.origin)
                return [self.status]
            self.status = self._status("error" if ev.kind == "error" else "skip", ev.message, ev.origin)
            return [self.status]
        warn = self._load_cfg()
        if self.finish and ev.state.run_id and ev.state.run_id != self.finish.get("run_id"):
            self.finish = None                 # a new career started
        self.last_state, self.last_origin = ev.state, ev.origin
        self.state_lineage = self.lineage
        self.automatic = None
        try:
            plan = self.planner.context(self.store(), self.cfg) if self.planner else {}
            if self.planner and self.sparks:           # the parent skill list (gm.skills.ParentGoal)
                self.cfg["parent_goal"] = dict(
                    name=plan.get("preset"), must=plan.get("must"), nice=plan.get("nice"), watch=plan.get("watch"),
                    roster_best=viability.roster_best(plan, self.sparks.roster.get("rows", [])),
                    parents=self.sparks.legacies(self.lineage, self.planner.rentals, self.planner.rental_ids))
            automatic = advise(ev.state, self.cfg, self.store())
            advice = automatic
            if automatic.skills:
                saved = read_json(self._skill_path(), {})
                if isinstance(saved, dict) and saved.get("career") == self._skill_career():
                    # Confirmed purchases disappear from the shop and release their reservation.
                    with contextlib.suppress(ValueError, TypeError):
                        advice = self._customize(automatic, saved, restoring=True)
            data = advice_to_dict(ev.state, advice, self.cfg)
            if ev.races and data.get("race_result"):
                from gm.race_watch import career_review
                result = data["race_result"]
                result["review"] = career_review(result, ev.races, self.race_revision)
            if self.planner:
                data["careerPlan"] = plan
                data["sparkPresets"] = self.planner.preset_names()
            if ev.state.inspirations or (self.lineage and self.sparks and ev.state.turn <= 55):
                goal = ev.state.stat_model.targets.goal if ev.state.stat_model else None
                panel = inspiration_panel(
                    ev.state, self.lineage, self.sparks.roster.get("rows", []) if self.sparks else [],
                    parents=self.cfg["parent_goal"]["parents"] if self.planner and self.sparks else None,
                    tables=self.sparks.catalog.get("affinity") if self.sparks else None,
                    names=self.sparks.catalog.get("names") if self.sparks else None,
                    distance=goal.distance if goal else None)
                if panel.get("preview") or ev.state.inspirations:
                    data["inspiration"] = panel
            self.automatic = automatic
        except Exception as e:      # noqa: BLE001 – a bad hand-made state must not kill the server
            self.status = self._status("error", f"advise failed: {type(e).__name__}: {e}", ev.origin)
            return [self.status]
        self.count += 1
        self.latest = {"type": "advice", "data": data,
                       "meta": {"advisor": self.advisor, "origin": ev.origin, "source": self.source.describe(), "at": ev.at,
                                "seq": self.count, "config": str(self.config_path), "warning": warn}}
        self.status = self._status("warn" if warn else "ok", warn or f"turn {ev.state.turn} from {ev.origin}", ev.origin)
        return [self.latest, self.status]

    def handle_finish(self, ev: SourceEvent) -> list[dict]:
        from gm.finish import secret_events
        if self.cfg is None:
            self._load_cfg()
        fin = dict(ev.finish)
        try:
            fin["secret_events"] = secret_events(fin, self.cfg or {})
        except Exception:           # noqa: BLE001 – the screen still shows without them
            fin["secret_events"] = []
        first = not self.finish or self.finish.get("run_id") != fin["run_id"]
        self.finish = fin
        self.status = self._status("ok", f"career finished: {fin['name']} {fin['grade']}", ev.origin)
        if first and self.on_finish:
            self.on_finish(fin["run_id"])
        return [{"type": "finish", "data": fin}, self.status]

    def store(self) -> TargetStore:
        return TargetStore(self.store_path) if self.store_path else default_store(self.cfg or {})

    def rescore(self) -> list[dict]:
        """Re-run the advisor on the latest state (after a target edit)."""
        if self.last_state is None:
            return []
        return self.handle(SourceEvent("state", self.last_origin or "targets", state=self.last_state))

    def select_advisor(self, advisor: str) -> list[dict]:
        """Switch all connected panels together, including while waiting for a run."""
        previous = self.advisor, self.cfg, self.latest, self.status, self.count, self.automatic
        self.advisor = advisor
        self.cfg = {**self.cfg, "advisor": advisor}
        try:
            if self.finish or self.last_state is None:
                self.latest = None
                self.status = {**self.status, "meta": {**self.status["meta"], "advisor": advisor}}
                messages = [self.status]
            else:
                messages = self.rescore()
                if self.status["meta"]["level"] == "error":
                    raise ValueError(self.status["meta"]["message"])
            self.advisor_path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.advisor_path.with_suffix(".advisor.tmp")
            tmp.write_text(advisor, encoding="utf-8")
            tmp.replace(self.advisor_path)
            return messages
        except Exception:
            self.advisor, self.cfg, self.latest, self.status, self.count, self.automatic = previous
            raise

    def _skill_path(self):
        # A skill edit must not create a stat override or change the character defaults.
        return self.store().path.with_suffix(".skills.json")

    def _skill_career(self):
        s = self.last_state
        return [run_key(s), s.start_time, s.card_id]

    def _customize(self, automatic, body, *, restoring=False):
        offered = {o.id for o in automatic.skills.options}

        def ids(key):
            values = body.get(key)
            if not isinstance(values, list) or not all(type(v) is int for v in values):
                raise ValueError("Choose skills from the current shop.")
            chosen = frozenset(values)
            return chosen & offered if restoring else chosen

        rules = skills.SkillRules(ids("required"), ids("excluded"))
        shop = skills.customize(self.last_state, self.cfg, automatic.skills, rules)
        return replace(automatic, skills=shop)

    def edit_skills(self, body):
        """Only recalculate purchase lists. Never mutate the game state or the automatic baseline."""
        state = self.last_state
        if (self.phase != "career" or self.finish or not state or not self.latest
                or not self.automatic or not self.automatic.skills
                or type(body.get("seq")) is not int or body["seq"] != self.count
                or body.get("run") != run_key(state)):
            return 409, {"error": "The shop changed. Check the latest list and try again."}
        try:
            advice = self._customize(self.automatic, body)
        except ValueError as exc:
            return 400, {"error": str(exc)}
        data = self.latest["data"]
        shop = skills_dict(advice.skills, state)
        shop["targets"] = data["skills"].get("targets")
        updated = dict(data, skills=shop, career_check=viability.assess(state, advice.stats, shop),
                       rating=rating_dict(state, advice), final=final_dict(state, advice))
        try:
            write_json(self._skill_path(), dict(career=self._skill_career(),
                                                required=shop["required"], excluded=shop["excluded"]))
        except OSError:
            return 500, {"error": "Could not save skill choices. Previous plan kept."}
        self.count += 1
        self.latest = dict(self.latest, data=updated, meta=dict(self.latest["meta"], seq=self.count))
        return 200, {"ok": True, "seq": self.count}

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
            if entry is not None:
                name = body.get("spark_preset", old.get("spark_preset"))
                if name:
                    if not self.planner or name not in self.planner.preset_names():
                        return 400, {"ok": False, "error": "Choose an existing spark preset."}
                    entry["spark_preset"] = name
                else:
                    entry.pop("spark_preset", None)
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
        was_active = self.phase == "career"
        for ev in events:
            if self.sparks and (ev.veterans or ev.added_veterans):
                try:
                    await asyncio.to_thread(self.sparks.ingest, ev.veterans or ev.added_veterans,
                                            ev.at, additions=not ev.veterans)
                except (KeyError, ValueError, TypeError, OSError):
                    import logging
                    logging.getLogger(__name__).exception("Invalid veteran snapshot, keeping previous list")
            await self.broadcast(self.handle(ev))
        if was_active and self.phase != "career" and not self.finish and self.on_idle:
            self.on_idle()

    async def pump(self) -> None:
        while True:
            try:
                events = await asyncio.to_thread(self.source.poll)
            except Exception as e:  # noqa: BLE001
                events = [SourceEvent("error", self.source.describe(), message=f"poll failed: {e}")]
            await self.process(events)
            self.alerts.check(self.training, time.time())
            await asyncio.sleep(self.source.interval)

    def snapshot(self) -> list[dict]:
        return (([self.latest] if self.latest else []) + ([{"type": "finish", "data": self.finish}] if self.finish else [])
                + [self.status])


class Updater:
    """The update notice (gm/update.py): checks GitHub in the background on start and every
    `EVERY` seconds, unless config.yaml says `updates: {check: false}`. Installing is offered
    only between careers (no run going, or the end-of-career screen), never mid-career."""

    EVERY = 6 * 3600

    def __init__(self, hub: Hub, check=None, can_install=None):
        from gm import update
        self.hub = hub
        self._check = check or update.check
        self._can_install = can_install or update.can_install
        self.available: dict | None = None
        self.checked_at = 0.0
        self.error: str | None = None
        self.installing = False
        self.install_error: str | None = None
        self._lock = threading.Lock()
        self._stop = threading.Event()

    def enabled(self) -> bool:
        cfg = self.hub.cfg or {}
        return (cfg.get("updates") or {}).get("check", True) is not False

    def check_now(self) -> None:
        if not self.enabled():
            return
        try:
            self.available, self.error = self._check(), None
        except Exception as e:      # noqa: BLE001 – offline, rate-limited, GitHub down: stay quiet
            self.error = f"{type(e).__name__}: {e}"
        self.checked_at = time.time()

    def start(self, delay: float = 5) -> None:
        def loop():
            if self._stop.wait(delay):
                return
            while True:
                self.check_now()
                if self._stop.wait(self.EVERY):
                    return
        threading.Thread(target=loop, name="update-check", daemon=True).start()

    def stop(self) -> None:
        self._stop.set()

    def between_careers(self) -> bool:
        h = self.hub
        if getattr(h, "phase", None) in ("training", "selection"):
            return False
        return h.finish is not None or h.last_state is None or h.last_state.turn >= 78

    def snapshot(self) -> dict:
        from gm.version import VERSION
        return {"current": VERSION, "available": self.available, "checked_at": self.checked_at,
                "enabled": self.enabled(), "can_install": self._can_install(),
                "between_careers": self.between_careers(), "installing": self.installing,
                "install_error": self.install_error}

    def install(self) -> str | None:
        """Start the download and setup in the background; returns why it can't, or None."""
        if not self.available:
            return "no update available"
        if not self._can_install():
            return "only the installed app updates itself: download the setup from the release page"
        if not self.between_careers():
            return "a career is in progress: update when it ends"
        with self._lock:
            if self.installing:
                return "already updating"
            self.installing, self.install_error = True, None
        threading.Thread(target=self._install, args=(self.available,), name="update", daemon=True).start()
        return None

    def _install(self, info: dict) -> None:
        from gm import update
        try:
            setup = update.download(info)
            update.run_setup(setup)          # stops this app, installs, starts the new version
        except Exception as e:      # noqa: BLE001
            self.install_error = f"{type(e).__name__}: {e}"
            self.installing = False


class ReportBuilder:
    """Rebuild, in a background process, one at a time: first the event database
    (tools/build_event_db.py: new previews and outcomes seen), then the run reports
    (tools/report.py), so the reports use the fresh odds. The panel reloads the database after."""

    def __init__(self, captures: str | Path | None, out: Path, hub: Hub | None = None):
        self.hub = hub
        self.captures = Path(captures) if captures else None
        self.out = out
        self.lock = threading.Lock()
        self.files_lock = threading.Lock()
        self.running = False
        self.last: dict | None = None          # {"ok", "at", "seconds", "message"}
        self.queued: list[tuple[str | None, bool]] = []
        self.feedback = FEEDBACK
        self.reporter = None

    def repair(self) -> bool:
        return self.start(repair=True)

    def cleanup_enabled(self) -> bool:
        """Only the desktop data folder. Never a checkout, dump or custom capture path."""
        from gm.paths import APP
        return bool(self.reporter and self.reporter.on() and self.hub and self.captures
                    and ROOT != APP and self.captures.resolve() == ROOT / "captures"
                    and self.hub.config_path.resolve() == ROOT / "config.yaml"
                    and self.out.resolve() == ROOT / "runs" / "report"
                    and self.feedback.resolve() == ROOT / "runs" / "feedback"
                    and self.hub.cfg and (self.hub.cfg.get("reports") or {}).get("cleanup_sent", True) is True)

    def cleanup(self, confirmed: set[str]) -> None:
        """The sender retries every minute. Never race a rebuild or remove the displayed finish."""
        def allowed(run):
            return (self.cleanup_enabled() and not self.running
                    and run != getattr(self.hub.last_state, "run_id", None)
                    and run != (self.hub.finish or {}).get("run_id"))

        if not self.cleanup_enabled() or not self.files_lock.acquire(blocking=False):
            return
        try:
            removed = retention.cleanup(ROOT, confirmed, allowed=allowed)
            if removed:
                print(f"Cleared {removed} raw capture files from confirmed careers")
        finally:
            self.files_lock.release()

    def start(self, run_id: str | None = None, *, repair=False) -> bool:
        """Everything, or only the career `run_id` (when it ends: its report and decision log)."""
        if self.captures is None:
            return False
        job = (run_id, repair or bool(run_id))
        with self.lock:
            if self.running:
                if job not in self.queued:
                    self.queued.append(job)
                return True
            self.running = True
        threading.Thread(target=self._drain, args=job, daemon=True).start()
        return True

    def _drain(self, run_id, repair):
        while True:
            with self.files_lock:
                self._run(run_id, repair)
            with self.lock:
                if not self.queued:
                    self.running = False
                    return
                run_id, repair = self.queued.pop(0)

    def _step(self, script: str, *args: str) -> tuple[bool, str]:
        from gm.paths import APP
        # the desktop app (gm/desktop.py) is one exe: it runs a tool when called with --tool
        cmd = [sys.executable, "--tool", script] if getattr(sys, "frozen", False) else [sys.executable, str(APP / "tools" / script)]
        r = subprocess.run([*cmd, str(self.captures), *args], cwd=ROOT, capture_output=True, text=True, timeout=1800,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        ok = r.returncode == 0
        if not ok and r.stderr:
            print(f"{script} failed:\n{r.stderr.strip()}")          # the whole trace goes to gm-advisor.log
        lines = ((r.stdout or r.stderr if ok else r.stderr or r.stdout) or "").strip().splitlines()
        return ok, lines[-1] if lines else f"{script}: exit {r.returncode}"

    def _run(self, run_id: str | None = None, repair=False) -> None:
        t0 = time.time()
        try:
            advisor = self.hub.advisor if self.hub else "stable"
            indexing = self.cleanup_enabled()
            # One initial harvest for careers sent before this version. Ordinary
            # startup repairs can keep using the saved ranges after that.
            refresh = bool(run_id) or not repair or (indexing and not (ROOT / "runs" / retention.INDEX).is_file())
            ok, msg = self._step("build_event_db.py") if refresh else (True, "")
            if ok or repair:
                if refresh and ok:
                    import gm.events as _events
                    _events._table = None
                refreshed = refresh and ok
                only = ["--run-id", run_id] if run_id else []
                if refreshed and indexing:
                    only.append("--index-captures")
                if repair:
                    only.append("--repair")
                    if self.hub and self.hub.phase == "career" and self.hub.last_state:
                        active = self.hub.last_state.run_id
                        if active and active != run_id:
                            only.extend(["--exclude-run", str(active)])
                ok, msg = self._step("report.py", "--out", str(self.out), "--json", str(self.feedback),
                                     "--advisor", advisor, *only)
                if ok and refreshed:
                    msg += "; event database rebuilt"
                elif ok and refresh:
                    msg += "; event database refresh failed"
            else:
                msg = f"event database: {msg}"
            self.last = {"ok": ok, "message": msg}
        except Exception as e:      # noqa: BLE001
            self.last = {"ok": False, "message": f"{type(e).__name__}: {e}"}
        self.last.update(at=time.time(), seconds=round(time.time() - t0), run_id=run_id)


def list_reports(folder: Path) -> list[dict]:
    """Careers with a report, newest first: file, number, run id, title line, turns line."""
    out = []
    for p in folder.glob("career-*.md") if folder.is_dir() else ():
        m = CAREER_FILE.fullmatch(p.name)
        if not m:
            continue
        try:
            head = p.read_text(encoding="utf-8").splitlines()[:3]
        except OSError:
            continue
        title = head[0].lstrip("# ").strip() if head else p.stem
        turns = next((x.split(";")[0].split(".")[0] for x in head[1:] if x.startswith("Turns")), "")
        html = p.with_suffix(".html")
        out.append({"file": html.name if html.is_file() else p.name, "career": int(m.group(1)), "run": m.group(2),
                    "title": title, "turns": turns, "mtime": p.stat().st_mtime})
    return sorted(out, key=lambda r: -r["career"])


def feedback_pairs(run_id: str | None = None):
    """Read the exact bytes we'll export. A report without decisions isn't ready."""
    from gm.reporting import read_pair
    for p in sorted(FEEDBACK.glob("career-*.json")):
        report = REPORTS / p.with_suffix(".md").name
        match = CAREER_FILE.fullmatch(report.name)
        if not match or (run_id is not None and match[2] != run_id):
            continue
        pair = read_pair(p, report, match[2])
        if pair:
            yield pair


def feedback_summary(run_id: str) -> dict | None:
    """Agreement per kind and the biggest differences, from the career's decision log."""
    for p, d, _, _ in feedback_pairs(run_id):
        top = [{"kind": x["kind"], "turn": x["turn"], "title": x["title"], "lost": x["lost"], "status": x["status"],
                "advisor": (x.get("advisor") or {}).get("label"), "player": x["player"]}
               for x in d.get("differences") or () if x["status"] == "miss"][:5]
        return {"agreement": d.get("agreement") or {}, "differences": top, "file": p.name}
    return None


def feedback_archive(run_id: str | None = None) -> bytes | None:
    import io
    import zipfile
    from gm.version import VERSION
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        readme = [f"Rice Shower Advisor {VERSION} feedback, {time.strftime('%Y-%m-%d %H:%M')}.",
                  "feedback/: one decision log per career (advisor vs player on every screen).",
                  "report/: the same careers as readable reports."]
        z.writestr("README.txt", "\n".join(readme) + "\n")
        included = set()
        for p, d, raw, md in feedback_pairs():
            z.writestr(f"feedback/{p.name}", raw)
            z.writestr(f"report/{p.stem}.md", md)
            included.add(str(d["run_id"]))
        if not included or (run_id is not None and run_id not in included):
            return None
        cfg = ROOT / "config.yaml"
        if cfg.is_file():
            z.write(cfg, "config.yaml")
    return buf.getvalue()


def create_app(source: StateSource, config_path: str | Path | None = None,
               store_path: str | Path | None = None, resume: list[SourceEvent] | None = None,
               captures: str | Path | None = None) -> FastAPI:
    """`store_path`: target overrides JSON (default: config `targets.store`, runs/targets.json).
    `resume`: events shown before the source sends anything (the last saved state).
    `captures`: the folder the reports are rebuilt from (None = no rebuild button)."""
    hub = Hub(source, config_path, store_path)
    hub._load_cfg()   # fail fast on a broken config at startup

    sparks = SparkStore(hub.config_path.parent / "runs" / "sparks", lambda: hub.cfg)
    hub.sparks = sparks
    hub.planner = CareerSetup(sparks)

    live = LiveSetup(hub.planner, captures)
    hub.probe = None

    async def watch_probe():
        previous = None
        observed = False
        outside = None
        while True:
            if hub.phase in ("setup", "training") and previous != hub.phase:
                live.refresh()
            previous = hub.phase
            if hub.phase == "setup" or (captures and hub.phase == "idle"):
                frame = await asyncio.to_thread(read_probe, live.probe, hub.planner)
                if frame and hub.phase == "idle":
                    await hub.process([SourceEvent("skip", "Hachimi", phase="setup")])
                if frame:
                    observed = True
                    outside = None
                elif frame == {} and observed and hub.phase == "setup":
                    outside = outside or time.monotonic()
                    if time.monotonic()-outside > 3:
                        # Leaving the setup view can precede the start packet.
                        # Keep the staged plan until the feed confirms the transition.
                        hub.phase = "idle"
                        hub.status = hub._status("ok", "Outside career setup", "Hachimi")
                        await hub.broadcast([hub.status])
                        observed = False
                else:
                    outside = None
                hub.probe = (frame or None) if hub.phase=="setup" else None
            else:
                observed = False
                hub.probe = None
            if hub.phase == "career" and (captures or getattr(source, "name", "") in ("carrotblender", "relay", "dump")):
                active = await asyncio.to_thread(skill_selection, live.probe)
                if hub.phase == "career" and active != hub.skill_selection:
                    hub.skill_selection = active
                    hub.status = {**hub.status, "meta": {**hub.status["meta"], "skill_selection": active}}
                    await hub.broadcast([hub.status])
            await asyncio.sleep(.25 if hub.phase in ("setup", "career") else .85)

    async def watch_master():
        while True:
            await asyncio.to_thread(sparks.refresh)
            await asyncio.sleep(30)

    @contextlib.asynccontextmanager
    async def lifespan(app: FastAPI):
        await asyncio.to_thread(source.start)
        if captures and not sparks.catalog:
            await asyncio.to_thread(sparks.refresh)
        await asyncio.to_thread(restore_roster, sparks, live.folder)
        await hub.process(resume or [])                                   # the last saved state, if any
        await hub.process(await asyncio.to_thread(source.poll))   # snapshot ready before the first client
        if hub.on_finish is None:
            hub.on_finish = app.state.builder.start
        hub.on_idle = app.state.builder.repair
        hub.on_idle()
        task = asyncio.create_task(hub.pump())
        watcher = asyncio.create_task(watch_master())
        observer = asyncio.create_task(watch_probe())
        app.state.updater.start()                                          # update notice (gm/update.py)
        app.state.reporter.start()                                         # tester builds (gm/reporting.py)
        try:
            yield
        finally:
            app.state.updater.stop()
            app.state.reporter.stop()
            observer.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await observer
            watcher.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await watcher
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
            await asyncio.to_thread(source.stop)

    app = FastAPI(title="Rice Shower Advisor", lifespan=lifespan)
    app.state.hub = hub
    app.state.live_setup = live
    app.state.reports = REPORTS
    app.state.builder = ReportBuilder(captures, REPORTS, hub)
    app.state.updater = Updater(hub)
    from gm.reporting import Reporter
    app.state.reporter = Reporter(
        hub.config_path.parent / "runs" / "reporting.json", lambda: FEEDBACK, feedback_pairs,
        busy=lambda: app.state.builder.running,
        cleanup=app.state.builder.cleanup,
        allowed=lambda: ((hub.cfg or {}).get("reports") or {}).get("auto_send", True) is not False)
    app.state.builder.reporter = app.state.reporter

    import sys
    from capture.source import CarrotBlenderUdp
    from gm.connection import Connection
    monitor = Connection(source) if sys.platform == "win32" and isinstance(source, CarrotBlenderUdp) else None

    @app.get("/api/connection")
    def connection():
        return monitor.check() if monitor else {"disabled": True}

    @app.get("/api/update")
    async def update_status():
        return JSONResponse(app.state.updater.snapshot())

    @app.post("/api/update/install")
    async def update_install():
        why = app.state.updater.install()
        return JSONResponse({"started": why is None, "error": why, **app.state.updater.snapshot()},
                            status_code=200 if why is None else 409)

    @app.get("/favicon.ico")
    async def favicon():
        return FileResponse(INDEX.parent.parent / "packaging" / "gm_advisor.ico", media_type="image/x-icon")

    @app.get("/")
    async def index():
        return FileResponse(INDEX, headers={"Cache-Control": "no-store"})

    @app.get("/overlay-preview")
    async def overlay_preview():
        return FileResponse(INDEX.with_name("overlay-preview.html"), headers={"Cache-Control": "no-store"})

    @app.get("/races")
    async def races_page(trials: str | None = None):
        if trials is not None:
            return RedirectResponse("/trials")
        return FileResponse(INDEX.with_name("races.html"), headers={"Cache-Control": "no-store"})

    @app.get("/trials")
    async def trials_page():
        return FileResponse(INDEX.with_name("trials.html"), headers={"Cache-Control": "no-store"})

    next_replay_search = 0.0
    initial_trials = None

    @app.get("/api/races/trials")
    @app.get("/api/trials")
    async def trial_history(revision: str = "", progressive: bool = False):
        nonlocal initial_trials
        pending = False
        if captures and progressive:
            if initial_trials is None:
                initial_trials = asyncio.create_task(asyncio.to_thread(hub.trials.scan, captures))
            pending = not initial_trials.done()
            if not pending:
                initial_trials.result()
        token = f"{hub.trial_revision}:{hub.race_revision}:{int(pending)}"
        if revision == token:
            return {"revision": token}
        loaded = {r["trial"] for r in hub.races if r.get("trial")}
        view = hub.trial_view
        data = await asyncio.to_thread(hub.trials.snapshot, None if pending else captures, loaded)
        return dict(data, revision=token, view=view, pending=pending)

    @app.get("/api/races")
    async def races(revision: str = "", follow: bool = False):
        nonlocal next_replay_search
        from gm.live_setup import probe_snapshot
        from gm.race_watch import match_clock, saved_replay
        snapshot = await asyncio.to_thread(probe_snapshot, live.probe, race=True) if follow else None
        clock = match_clock(snapshot, hub.races)
        if (clock and not clock["matched"] and isinstance(source, CarrotBlenderUdp)
                and time.monotonic() >= next_replay_search):
            next_replay_search = time.monotonic() + 2
            previous = hub.race_revision
            recovered = await asyncio.to_thread(saved_replay, snapshot)
            snapshot = await asyncio.to_thread(probe_snapshot, live.probe, race=True)
            candidates = [recovered, *hub.races[:5]] if recovered else []
            if (candidates and previous == hub.race_revision
                    and (match_clock(snapshot, candidates) or {}).get("matched")):
                hub.races = candidates
                hub.race_revision = str(time.time_ns())
            clock = match_clock(snapshot, hub.races)
        return {"revision": hub.race_revision, "clock": clock, "trial_revision": hub.trial_revision,
                "races": hub.races if revision != hub.race_revision else []}

    @app.get("/api/rank-icons")
    async def rank_icons():
        """The grades that have an icon in web/img/rank, with '+' encoded as 'p'."""
        icons = sorted(p.stem for p in RANK_ICONS.glob("*.png")) if RANK_ICONS.is_dir() else []
        return JSONResponse({"icons": icons})

    @app.get("/img/grandmasters/{name}")
    async def grandmasters_icon(name: str):
        icon = GM_ICONS / name
        if name not in GM_ICON_FILES or not icon.is_file():
            return Response(status_code=404)
        return FileResponse(icon, media_type="image/" + icon.suffix[1:], headers={"Cache-Control": "max-age=86400"})

    @app.get("/img/mood/{label}.png")
    async def mood_icon(label: str):
        if label not in MOOD_LABELS.values():
            return Response(status_code=404)
        icon = INDEX.parent / "img" / "mood" / f"{label}.png"
        if not icon.is_file():
            return Response(status_code=404)
        return FileResponse(icon, headers={"Cache-Control": "max-age=86400"})

    @app.get("/img/rank/{name}")
    async def rank_icon(name: str):
        p = RANK_ICONS / name
        if not RANK_ICON_FILE.fullmatch(name) or not p.is_file():
            return Response(status_code=404)
        return FileResponse(p, headers={"Cache-Control": "max-age=86400"})

    @app.get("/api/latest")
    async def latest():
        return JSONResponse({"advice": hub.latest, "status": hub.status})

    @app.post("/api/advisor")
    async def post_advisor(body: dict = Body(...)):
        advisor = body.get("advisor")
        if advisor not in ("stable", "experimental"):
            return JSONResponse({"error": "Choose Stable or Experimental."}, status_code=400)
        try:
            messages = hub.select_advisor(advisor)
        except (OSError, ValueError):
            return JSONResponse({"error": "Could not switch advisor. Previous selection kept."}, status_code=500)
        await hub.broadcast(messages)
        return {"advisor": advisor}

    @app.post("/api/targets")
    async def post_targets(body: dict = Body(...)):
        code, resp = hub.save_targets(body)
        if code == 200:
            await hub.broadcast(hub.rescore())
            data = (hub.latest or {}).get("data") or {}
            resp["targets"] = data.get("targets")
            resp["stats"] = data.get("stats")
        return JSONResponse(resp, status_code=code)

    @app.post("/api/skills")
    async def post_skills(body: dict = Body(...)):
        code, result = hub.edit_skills(body)
        if code == 200:
            # A connected panel can refresh just the lists. Reconnects still get a full snapshot.
            await hub.broadcast([dict(hub.latest, skill_edit=True)])
        return JSONResponse(result, status_code=code)

    @app.get("/report/{name}")
    @app.get("/report/", include_in_schema=False)
    async def run_report(name: str = "index.html"):
        p = app.state.reports / name
        if not REPORT_FILE.fullmatch(name) or not p.is_file():
            return HTMLResponse("<p>No run report yet. Write one with <code>py tools/report.py captures</code> "
                                "(it goes to runs/report/).</p>", status_code=404)
        return FileResponse(p, headers={"Cache-Control": "no-store"})

    @app.get("/career-setup")
    def career_page():
        return FileResponse(INDEX.with_name("career_setup.html"), headers={"Cache-Control": "no-store"})

    @app.get("/api/career-setup")
    async def career_setup():
        planner = hub.planner
        data = await asyncio.to_thread(planner_data, sparks, planner.rentals)
        data.update(events=list(pvp_events(hub.cfg).values()), links=planner.data["links"],
                    pending=planner.data.get("pending"), phase=hub.phase, seq=planner.seq,
                    warning=sparks.warning, training=hub.training)
        return JSONResponse(data, headers={"Cache-Control": "no-store"})

    @app.post("/api/training-alert")
    async def training_alert(body: dict = Body(...)):
        if not hub.alerts.available:
            return JSONResponse({"error": "Windows alerts unavailable."}, status_code=400)
        if not hub.training or hub.training["start"] != body.get("start"):
            return JSONResponse({"error": "Independent run changed."}, status_code=409)
        if type(body.get("enabled")) is not bool:
            return JSONResponse({"error": "Choose whether to enable alerts."}, status_code=400)
        try:
            hub.alerts.configure(body["enabled"])
        except OSError:
            return JSONResponse({"error": "Could not save notification preference."}, status_code=500)
        hub.training["notify"] = hub.alerts.enabled
        hub.alerts.check(hub.training, time.time())
        hub.status = hub._status("ok", "Independent training")
        await hub.broadcast([hub.status])
        return {"enabled": hub.alerts.enabled}

    @app.post("/api/training-preset")
    async def training_preset(body: dict = Body(...)):
        planner = hub.planner
        run = planner.run
        if not run or not hub.training or hub.training["start"] != body.get("start"):
            return JSONResponse({"error":"Independent run changed."}, status_code=409)
        name = body.get("preset")
        if name not in planner.preset_names():
            return JSONResponse({"error":"Unknown preset."}, status_code=400)
        store = hub.store()
        store.set_run(run, {**(store.run(run) or {}), "spark_preset":name})
        hub.training["plan"] = planner.context(store, hub.cfg)
        hub.status = hub._status("ok", "Independent training")
        await hub.broadcast([hub.status])
        return {"preset":name}

    @app.get("/api/setup-live")
    async def setup_live(agenda_revision: int = -1):
        planner = hub.planner
        return JSONResponse(dict(frame=hub.probe if hub.phase=="setup" else None,
                                 agendaRevision=planner.agenda_revision,
                                 agendas=planner.agendas if hub.phase=="setup" and
                                 agenda_revision != planner.agenda_revision else None,
                                 phase=hub.phase, seq=hub.planner.seq), headers={"Cache-Control":"no-store"})

    @app.post("/api/setup-forecast")
    async def setup_forecast(body: dict = Body(...)):
        try:
            return await asyncio.to_thread(live.report, body, hub.training, hub.lineage)
        except BAD + (sqlite3.Error,):
            return {"error":"Forecast unavailable. Check the game database and selected lineup."}

    @app.post("/api/career-setup")
    async def stage_career(body: dict = Body(...)):
        if hub.phase != "setup" or body.get("seq") != hub.planner.seq:
            return JSONResponse({"error": "This setup has ended or changed. Reopen the current setup."}, status_code=409)
        try:
            if body.get("clear"):
                hub.planner.update(pending=None)
                return {"pending": None}
            return hub.planner.stage(body, hub.cfg)
        except (ValueError, TypeError) as exc:
            return JSONResponse({"error": str(exc)}, status_code=400)

    @app.get("/presets")
    def presets_page():
        return FileResponse(INDEX.with_name("presets.html"), headers={"Cache-Control": "no-store"})

    @app.get("/api/sparks")
    def spark_data(revision: int = -1):
        data = sparks.snapshot(revision)
        return Response(status_code=204) if data is None else JSONResponse(data, headers={"Cache-Control": "no-store"})

    @app.get("/api/sparks/offers")
    async def spark_offers():
        snapshot = hub.offers
        result = await asyncio.to_thread(sparks.offer_data, *snapshot, rentals=hub.planner.rentals,
                                         rental_ids=hub.planner.rental_ids, reroll=hub.reroll) if snapshot else {"offers": []}
        result["plan"] = hub.planner.context(hub.store(), hub.cfg)
        return result

    @app.post("/api/sparks/import")
    def import_presets(body: dict = Body(...)):
        try:
            sparks.import_presets(body)
        except ValueError as exc:
            return JSONResponse({"error": str(exc)}, status_code=400)
        return {"ok": True}

    @app.post("/api/sparks/presets")
    async def save_preset(body: dict = Body(...)):
        try:
            sparks.save(body)
        except ValueError as exc:
            return JSONResponse({"error": str(exc)}, status_code=400)
        if hub.phase == "career" and hub.latest and hub.latest["data"].get("careerPlan", {}).get("preset") == body["name"]:
            await hub.broadcast(hub.rescore())
        return {"ok": True}

    @app.post("/api/sparks/roster")
    def import_roster(body: list = Body(...)):
        try:
            sparks.ingest(body)
        except (ValueError, KeyError, TypeError, OverflowError):
            return JSONResponse({"error": "Choose a veteran list exported as JSON."}, status_code=400)
        return {"ok": True}

    @app.post("/api/sparks/refresh")
    def refresh_sparks():
        sparks.refresh(force=True)
        return {"warning": sparks.warning}

    @app.get("/reports")
    async def reports_page():
        return FileResponse(REPORTS_PAGE, headers={"Cache-Control": "no-store"})

    @app.get("/api/reports")
    async def reports_list():
        b = app.state.builder
        return JSONResponse({"careers": list_reports(app.state.reports),
                             "has_index": (app.state.reports / "index.html").is_file(),
                             "has_results": (app.state.reports / "results.html").is_file(),
                             "can_build": b.captures is not None, "building": b.running, "last_build": b.last})

    @app.post("/api/reports/build")
    async def reports_build():
        ok = app.state.builder.start()
        return JSONResponse({"started": ok, "building": app.state.builder.running},
                            status_code=200 if ok else 409)

    @app.get("/api/reporting")
    def reporting():
        return {**app.state.reporter.snapshot(), "cleanup_sent": app.state.builder.cleanup_enabled()}

    @app.post("/api/reporting")
    def post_reporting(body: dict = Body(...)):
        """The panel's switch and name field, and `seen`: the notice was on screen."""
        try:
            app.state.reporter.configure(body.get("enabled"), body.get("tester"), body.get("seen") is True)
            return reporting()
        except OSError:
            return JSONResponse({"error": "Could not save the setting."}, status_code=500)

    @app.get("/api/finish")
    async def finish():
        """The end-of-career screen: the summary, plus the advisor's numbers once the career's
        decision log is written (runs/feedback)."""
        fin = hub.finish
        if not fin:
            return JSONResponse({"finish": None})
        b = app.state.builder
        building = b.running
        advisor = None if building else feedback_summary(fin["run_id"])
        return JSONResponse({"finish": fin, "advisor": advisor,
                             "building": building, "can_build": b.captures is not None})

    @app.get("/feedback.zip")
    async def feedback_zip(run_id: str | None = None):
        """Every career's decision log and report, plus the app version and config, in one zip
        for testers to send back. No captures: those hold account data."""
        if app.state.builder.running:
            return Response("Reports are still being built. Try again when finished.",
                            status_code=409, media_type="text/plain")
        if run_id is None and hub.finish:
            run_id = hub.finish["run_id"]
        data = await asyncio.to_thread(feedback_archive, run_id)
        if data is None:
            return Response("No complete feedback available. Open Reports and select Rebuild reports.",
                            status_code=409, media_type="text/plain")
        name = f"rice-shower-advisor-feedback-{time.strftime('%Y%m%d-%H%M')}.zip"
        return Response(data, media_type="application/zip",
                        headers={"Content-Disposition": f'attachment; filename="{name}"', "Cache-Control": "no-store"})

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
