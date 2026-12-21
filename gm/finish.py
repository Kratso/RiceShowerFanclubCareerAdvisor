"""The end of a career: the game's `single_mode_finish_common` response, summarised for the
panel's end-of-career screen, plus what the advisor knows about the run.

The response lists every trained umamusume of the account (`trained_chara`); the one this
career made is `trained_chara_id`. 0 there = the career ended without a trained umamusume
(deleted), and `parse_finish` returns None. Nothing about the player (viewer ids, names) is
kept: only the trainee's card, stats, grade, skills, races and sparks.
"""
from __future__ import annotations

import sqlite3
import time
from contextlib import closing

from .master import Master

STATS = (("speed", "speed"), ("stamina", "stamina"), ("power", "power"), ("guts", "guts"), ("wiz", "wit"))
_GRADES = ["G", "G+", "F", "F+", "E", "E+", "D", "D+", "C", "C+", "B", "B+", "A", "A+", "S", "S+", "SS", "SS+"]
SPARK_COLOR = {1: "blue", 2: "pink", 3: "green"}          # succession_factor.factor_type; others are white


def grade(rank: int) -> str:
    """The game's `rank` (1 = G ... 18 = SS+, 19 = UG, 20-28 = UG1-UG9, 29 = UF, ...) as its label."""
    if 1 <= rank <= len(_GRADES):
        return _GRADES[rank - 1]
    k = rank - len(_GRADES) - 1                          # 0 = UG
    if k < 0:
        return "?"
    tier, step = divmod(k, 10)
    return "U" + "GFEDCBA"[min(tier, 6)] + (str(step) if step else "")


def describe_sparks(factors, master: Master) -> list[dict]:
    ids = [int(f.get("factor_id") or 0) for f in factors or () if isinstance(f, dict)]
    info: dict[int, tuple[int, str]] = {}
    if ids and master.available and master.path:
        try:
            with closing(sqlite3.connect(f"file:{master.path.as_posix()}?mode=ro", uri=True)) as db:
                q = ",".join("?" * len(ids))
                types = dict(db.execute(f"select factor_id, factor_type from succession_factor where factor_id in ({q})", ids))
                names = dict(db.execute(f'select "index", text from text_data where category = 147 and "index" in ({q})', ids))
                info = {i: (types.get(i, 0), names.get(i, "")) for i in ids}
        except sqlite3.Error:
            info = {}
    out = []
    for i in ids:
        t, name = info.get(i, (0, ""))
        out.append({"id": i, "name": name or f"spark {i}", "stars": i % 100,
                    "color": SPARK_COLOR.get(t, "white")})
    order = {"blue": 0, "pink": 1, "green": 2, "white": 3}
    return sorted(out, key=lambda s: (order[s["color"]], -s["stars"]))


def parse_finish(data: dict, master: Master | None = None) -> dict | None:
    """The finished career's summary, or None when `data` isn't a finish response."""
    d = data.get("data", data) if isinstance(data, dict) else None
    f = d.get("single_mode_finish_common") if isinstance(d, dict) else None
    if not isinstance(f, dict):
        return None
    tid = f.get("trained_chara_id") or 0
    tc = next((t for t in f.get("trained_chara") or () if isinstance(t, dict) and t.get("trained_chara_id") == tid), None)
    if not tid or tc is None:
        return None
    if master is None:
        from .parse import default_master
        master = default_master()
    card = int(tc.get("card_id") or 0)
    info = f.get("chara_info") or {}
    caps = {name: int(info.get(f"max_{k}") or 0) for k, name in STATS}
    races = []
    for r in tc.get("race_result_list") or ():
        prog = int(r.get("program_id") or 0)
        try:
            name = (master.program_course.get(prog) or (f"race {prog}",))[0]
        except Exception:       # noqa: BLE001
            name = f"race {prog}"
        races.append({"turn": r.get("turn"), "program": prog, "name": name, "rank": r.get("result_rank")})
    skills = [int(s.get("skill_id") or 0) for s in tc.get("skill_array") or () if isinstance(s, dict)]
    return {
        "run_id": str(tc.get("single_mode_chara_id") or info.get("single_mode_chara_id") or ""),
        "card_id": card,
        "name": master.card_names.get(card) or master.chara_names.get(card // 100) or f"card {card}",
        "stats": {name: int(tc.get(k) or 0) for k, name in STATS},
        "caps": caps,
        "rank": int(tc.get("rank") or 0),
        "grade": grade(int(tc.get("rank") or 0)),
        "rank_score": int(tc.get("rank_score") or 0),
        "fans": int(tc.get("fans") or 0),
        "wins": int(tc.get("wins") or 0),
        "races": races,
        "skills": [{"id": s, "name": master.skill_names.get(s, f"skill {s}")} for s in skills],
        "sparks": describe_sparks(tc.get("factor_info_array"), master),
        "at": time.time(),
    }


def secret_events(summary: dict, cfg: dict) -> list[dict]:
    """The trainee's secret events that hang on race wins: earned (every race won) or missed
    (with the race that broke it). Events with other conditions are left out."""
    from . import characters as ch
    from .state import RunState
    st = RunState(turn=99, stats={}, energy=0, card_id=summary["card_id"])
    st.race_results = [(r["turn"], r["program"], r["rank"]) for r in summary["races"]]
    e = ch.entry(st, cfg) or {}
    out = []
    for se in e.get("secret_events") or ():
        reqs = se.get("win_all")
        if not reqs:
            continue
        status = [ch._won(st, r) for r in reqs]
        miss = next((r["race"] for r, s in zip(reqs, status) if not s), None)
        out.append({"name": se["name"], "earned": miss is None, "missed": miss})
    return out

