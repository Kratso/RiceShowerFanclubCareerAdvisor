"""Local setup snapshots, confirmed independent starts and read-only forecasts."""
from contextlib import closing
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sqlite3
import threading
import time

from capture.source import load_msgpack
from gm import master
from gm.skill_forecast import Model, tips
from gm.skill_targets import known_family, setup_coverage
from gm.spark_rating import loopas
from gm.sparks import EXAMPLES, signature
from plugins.setup_probe.agenda import schedule

BAD = (OSError, KeyError, ValueError, TypeError, IndexError, AttributeError, OverflowError)


def resolve(planner, parent):
    if not parent:
        return None
    guest = parent["rental"]
    pool = planner.rentals if guest else planner.sparks.roster.get("rows", [])
    matches = [r["trained_chara_id"] for r in pool
               if (planner.rental_ids.get(r["trained_chara_id"]) if guest else r["trained_chara_id"]) == parent["id"]
               and (r["card_id"], r["rank_score"]) == (parent["card"], parent["rank"])]
    return matches[0] if len(matches) == 1 else None


def restore_roster(sparks, folder):
    """First launch during an independent run may have missed the login packet."""
    if not folder or sparks.roster.get("rows"):
        return
    try:
        for ts, path in sorted(files_in(folder, "R"), reverse=True)[:500]:
            try:
                raw = path.read_bytes()
                if b"trained_chara" not in raw:
                    continue
                b = load_msgpack(raw=raw, request=False)["data"]
                rows = (b.get("single_mode_finish_common") or b).get("trained_chara") or b.get("trained_chara_array")
                if isinstance(rows, list) and rows:
                    sparks.ingest(rows, ts)
                    return
            except BAD:
                continue
    except OSError:
        pass


def probe_snapshot(folder, *, race=False):
    try:
        folder.mkdir(exist_ok=True, parents=True)
        for name in (("viewer.active", "race.active") if race else ("viewer.active",)):
            beat = folder / name
            if not beat.exists() or time.time()-beat.stat().st_mtime > 1:
                beat.touch()
        file = folder / "live.json"
        if abs(time.time()-file.stat().st_mtime) > (1.5 if race else 3):
            return None
        raw = json.loads(file.read_text(encoding="utf-8"))
        return raw if isinstance(raw, dict) else None
    except BAD:
        return None


def skill_selection(folder):
    return (probe_snapshot(folder) or {}).get("skill_selection") is True


def read_probe(folder, planner):
    try:
        raw = probe_snapshot(folder)
        if not raw:
            return None
        if raw.get("status") == "Outside career setup":
            return {}
        if raw.get("status") != "Live" or not raw.get("trainee"):
            return None
        parents = [raw.get("first"), raw.get("second")]
        preview = raw.get("preview")
        if preview and preview.get("slot") in (1, 2):
            parents[preview["slot"]-1] = preview.get("parent")
        deck = raw.get("deck") or {}
        agenda = raw.get("agenda")
        problem = raw.get("agendaError")
        if agenda is not None:
            if not isinstance(agenda, dict) or not isinstance(agenda.get("races"), list):
                problem, agenda = "Agenda unavailable", None
            elif agenda.get("count", len(agenda["races"])) != len(agenda["races"]):
                # The game can publish the new count before the list catches up.
                problem, agenda = "Agenda updating", None
        return dict(step=raw["step"], trainee=raw["trainee"], preview=preview.get("slot") if preview else None,
                    parents=[resolve(planner, p) for p in parents],
                    slots=[p and [p["card"], p["rank"], bool(p["rental"])] for p in parents],
                    deck=deck.get("cards", []), friend=raw.get("friend"), number=deck.get("id"),
                    agenda=agenda, agendaError=problem)
    except BAD:
        return None


def start_request(files, stamp, card, ids=None):
    for ts, path in sorted(files, key=lambda x: abs(x[0]-stamp)):
        if abs(ts-stamp) > 90:
            break
        try:
            raw = path.read_bytes()
            if b"priority_skill_array" not in raw:
                continue
            q = load_msgpack(raw=raw, request=False)
            a = q["single_mode_start_request_common"]["start_chara"]
            info = q["start_info"]
            parents = [a["succession_trained_chara_id_"+str(i)] for i in (1, 2)]
            if a["card_id"] != card or ids and parents != list(ids):
                continue
            return dict(trainee=card, parents=parents, scenario=a["scenario_id"],
                        guest=(a.get("rental_succession_trained_chara") or {}).get("trained_chara_id"),
                        deck=a["support_card_ids"], friend=a["friend_support_card_info"]["support_card_id"],
                        priority=[v["skill_id"] for v in info["priority_skill_array"]],
                        agenda=dict(races=[[v["year"], v["program_id"]] for v in info["race_array"]]))
        except BAD:
            continue


def files_in(folder, suffix):
    if folder and folder.is_dir():
        for f in os.scandir(folder):
            if f.name.endswith(suffix+".msgpack") and f.name[:-9].isdigit():
                yield int(f.name[:-9])/1e9, Path(f.path)


def completed(raw, requests):
    b = load_msgpack(raw=raw, request=False)["data"]
    log = b["progress_log_info"]
    c = b["end_info"]["chara_info"]
    ts = datetime.strptime(c["start_time"], "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc).timestamp()
    deck = [v["support_card_id"] for v in c["support_card_array"]]
    ids = [c["succession_trained_chara_id_"+str(i)] for i in (1, 2)]
    start = start_request(requests, ts, c["card_id"], ids)
    if not start or start["deck"]+[start["friend"]] != deck or start["scenario"] != c["scenario_id"]:
        return None
    return dict(run_id=c["single_mode_chara_id"], trainee=c["card_id"], deck=deck, priority=start["priority"], scenario=c["scenario_id"],
                inherit=tips(log["succession_gain_info"]), event=tips(log["event_gain_info"]),
                training={a["support_card_id"]:tips(a["gain_info"]) for a in log["support_card_gain_info_array"]})


class LiveSetup:
    def __init__(self, planner, captures):
        self.planner = planner
        self.folder = Path(captures) if captures else None
        self.probe = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "RiceSetupProbe"
        self.history = {}
        self.scanned = 0
        self.loading = False
        self.lock = threading.Lock()
        self.stamp = None
        self.started = None

    def refresh(self):
        if not self.folder or self.loading:
            return
        self.loading = True
        threading.Thread(target=self._scan, daemon=True).start()

    def _scan(self):
        try:
            requests = list(files_in(self.folder, "Q"))
            history = dict(self.history)
            newest = self.scanned
            for ts, path in files_in(self.folder, "R"):
                if ts <= self.scanned-5:
                    continue
                try:
                    raw = path.read_bytes()
                    newest = max(newest, ts)
                    if b"progress_log_info" in raw and b"end_info" in raw:
                        record = completed(raw, requests)
                        if record:
                            history.setdefault(record["run_id"], (ts, record))
                except BAD:
                    continue
            self.history, self.scanned = history, newest
        except OSError:
            pass
        finally:
            self.loading = False

    def training(self, timer, lineage):
        if self.started and self.started[0] == timer["start"]:
            return self.started[1]
        run = start_request(files_in(self.folder, "Q"), timer["start"], timer["card"], lineage[1:] if lineage else None)
        if run:
            guest = run.pop("guest")
            if guest:
                matches = [i for i, original in self.planner.rental_ids.items() if original == guest]
                run["parents"] = [i if i != guest else matches[0] if len(matches)==1 else None for i in run["parents"]]
            self.started = timer["start"], run
        return run

    def report(self, body, timer, lineage):
        with self.lock:
            sparks = self.planner.sparks
            path = master.resolve_path(sparks.cfg()).resolve()
            stamp = signature(path)
            if self.stamp != stamp:
                with closing(sqlite3.connect(path.as_uri()+"?mode=ro", uri=True)) as db:
                    self.model = Model(db)
                self.programs = schedule(path)
                self.stamp = stamp
            if timer:
                body = self.training(timer, lineage)
                if not body:
                    return dict(error="No matching independent start in local captures.")
                name = (timer.get("plan") or {}).get("preset")
            else:
                name = body.get("preset")
            p = sparks.saved.get(name, {})
            must, nice = loopas.get(name) or EXAMPLES.get(name) or (p.get("must", []), p.get("nice", []))
            model = self.model
            pool = {r["trained_chara_id"]:r for r in sparks.roster.get("rows", []) + self.planner.rentals}
            parents = [pool.get(i) for i in body["parents"]]
            deck = [i for i in body["deck"]+[body.get("friend")] if i]
            agenda = body.get("agenda")
            if len(deck)>6 or len(parents)!=2 or (agenda and len(agenda["races"])>128):
                raise ValueError()
            priority = body.get("priority", []) if timer else []
            run = dict(trainee=body["trainee"], deck=deck, priority=priority, family=[])
            complete = known_family(parents)
            if complete:
                run["family"] = model.sources(run["trainee"], *(model.family(r) for r in parents))
            scenario = body["scenario"] if timer else 5
            past = [v for ts,v in self.history.values() if v["scenario"]==scenario and (not timer or ts<timer["start"])]
            def forecast(ids):
                return [model.predict(run,i,past) for i in ids if i in model.keys]
            db_master = master.get_master(config=sparks.cfg())
            chains = db_master.support_chains
            steps = [max(total for _, total in chains[i].values()) if chains.get(i) else None for i in deck]
            # Ordinary and enhanced sparks can point to the same skill. Count it once.
            required = dict.fromkeys(map(model.targets.get, must))
            optional = dict.fromkeys(i for i in map(model.targets.get, nice) if i not in required)
            wanted = forecast(required)
            gaps = setup_coverage(db_master, run["trainee"], deck, complete, wanted) if wanted and not timer else []
            return dict(steps=steps, size=len(past), loading=self.loading, complete=bool(complete),
                        parents=[r and [model.cards.get(r["card_id"]),r["rank_score"]] for r in parents],
                        deck=[model.cards.get(i,str(i)) for i in deck], friend=bool(body.get("friend")),
                        must=wanted, gaps=gaps, nice=forecast(optional),
                        priority=forecast(priority), calendar=self.calendar(agenda, parents) if agenda else None)

    def calendar(self, agenda, parents):
        planned = agenda["races"]
        names = {s:n for s,n,_ in self.programs.values() if s}
        scheduled = {}
        unknown = 0
        for year, program in planned:
            saddle, name, grade = self.programs.get(program, (None,None,None))
            if saddle:
                scheduled.setdefault(saddle, []).append(year)
            elif not grade or grade==100:
                unknown += 1
        a,b = [set((p or {}).get("win_saddle_id_array", [])) & names.keys() for p in parents]
        rows = [[names[k], k in a, k in b, scheduled.get(k, [])]
                for k in sorted(a|b|scheduled.keys(), key=lambda k:(k in scheduled,k not in a&b,names[k]))]
        return dict(count=len(planned), unknown=unknown, updating=agenda.get("count",len(planned))!=len(planned),
                    rows=rows, scores=[[len(group & scheduled.keys()),len(group)] for group in (a&b,a,b)])
