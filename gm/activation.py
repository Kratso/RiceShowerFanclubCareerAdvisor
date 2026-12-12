"""How often a skill activates in Team Trials, and what it earns there (the SP optimizer's TT
objective, docs/sp_optimizer_exploration.md).

p(skill | TT slot, style, Wit) = share of the slot's courses where the skill's fixed conditions
can hold x its in-race trigger rate x the Wit roll (when the skill has one: `activate_lot`).

- Fixed conditions (distance, style, ground, track, rotation, season, weather, going, basis
  distance) are checked exactly against the TT course pool: the courses, seasons and weather of
  the captured TT races (`data/tt_activation.json`, built by tools/build_tt_activation.py).
- The in-race trigger rate starts from a prior by condition key (`PRIOR`) and is pulled toward
  what the captured TT replays show. Every runner of every captured race counts (ours, the
  opponent's, the NPCs), when its race and style meet the skill's fixed conditions; each
  observation is weighed by that runner's Wit roll.

Points per activation (master.mdb team_stadium_raw_score): gold 1,200, white 500.
"""
from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path

DATA = Path(__file__).resolve().parent.parent / "data" / "tt_activation.json"     # shipped (APP)
# Bonuses on every TT score line and the rating -> score rate (gm.ttlog, tools/tt_stats.py),
# measured on 7 captured sessions (2026-12): opponent +180%, support cards +28%; +1,000 team
# evaluation ~ +4,400 points per session. runs/tt/summary.json replaces them once written.
TT_DEFAULTS = {"opp_bonus": 1.80, "support_bonus": 0.28, "points_per_rating": 4.4}
GOLD_POINTS, WHITE_POINTS = 1200, 500
SMOOTH = 4.0                       # prior weight, in observations
FIXED = {"distance_type", "running_style", "ground_type", "track_id", "rotation", "season", "weather",
         "ground_condition", "is_basis_distance"}
# The in-race trigger's chance by condition key (the lowest factor of a branch wins; a branch
# with none of these keys: ALWAYS).
ALWAYS = 0.95
PRIOR = {
    "is_temptation": 0.15, "is_overtake": 0.45, "blocked_front": 0.4, "blocked_side": 0.4,
    "blocked_front_continuetime": 0.4, "blocked_side_continuetime": 0.4, "change_order_onetime": 0.45,
    "change_order_up_end_after": 0.5, "order": 0.55, "order_rate": 0.7, "popularity": 0.5,
    "post_number": 0.5, "hp_per": 0.7, "distance_diff_top": 0.6, "bashin_diff_behind": 0.55,
    "bashin_diff_infront": 0.55, "infront_near_lane_time": 0.55, "behind_near_lane_time": 0.55,
    "is_surrounded": 0.4, "near_count": 0.55, "activate_count_start": 0.6, "activate_count_middle": 0.6,
    "activate_count_later_half": 0.6, "activate_count_all": 0.6, "is_activate_other_skill_detail": 0.5,
    "running_style_count_nige_otherself": 0.6, "running_style_count_senko_otherself": 0.6,
    "running_style_count_sashi_otherself": 0.6, "running_style_count_oikomi_otherself": 0.6,
    "random_lot": 0.5, "is_move_lane": 0.6, "slope": 0.75, "down_slope_random": 0.75, "up_slope_random": 0.75,
    "remain_distance": 0.85, "lane_type": 0.6, "temptation_count": 0.3, "is_used_skill_id": 0.5,
}
STYLE_ID = {"nige": 1, "senko": 2, "sashi": 3, "oikomi": 4}
DIST_ID = {"short": 1, "mile": 2, "middle": 3, "long": 4}
SLOT = {1: "sprint", 2: "mile", 3: "medium", 4: "long"}          # TT slots; dirt is its own
_COND = re.compile(r"([a-z_0-9]+)(==|!=|>=|<=|>|<)(-?\d+)")


def distance_type(metres: int) -> int:
    return 1 if metres <= 1400 else 2 if metres <= 1800 else 3 if metres <= 2400 else 4


def slot_of(distance: str, ground: str = "turf") -> str:
    """The TT slot a run goal trains for: dirt, else its distance."""
    return "dirt" if ground == "dirt" else SLOT.get(DIST_ID.get(distance, 3), "medium")


@lru_cache(maxsize=4096)
def parse(text: str) -> tuple:
    """`a==1&b>=2@c==3` -> ((('a','==',1), ('b','>=',2)), (('c','==',3),)): alternatives of ANDs."""
    return tuple(tuple((k, op, int(v)) for k, op, v in _COND.findall(alt)) for alt in (text or "").split("@") if alt)


def branches(sid: int, master) -> tuple:
    """The skill's trigger: every (precondition alternative + condition alternative)."""
    pre, cond, _lot = master.skill_trigger.get(sid, ("", "", True))
    c = parse(cond) or ((),)
    p = parse(pre)
    return tuple(a + b for a in p for b in c) if p else c


def _ok(op: str, a: int, b: int) -> bool:
    return {"==": a == b, "!=": a != b, ">=": a >= b, "<=": a <= b, ">": a > b, "<": a < b}[op]


def fixed_ok(branch, ctx: dict) -> bool:
    return all(_ok(op, ctx[k], v) for k, op, v in branch if k in FIXED and k in ctx)


def eligible(sid: int, ctx: dict, master) -> bool:
    return any(fixed_ok(b, ctx) for b in branches(sid, master))


def prior(sid: int, master) -> float:
    """The in-race trigger's chance before any observation."""
    best = 0.0
    for b in branches(sid, master):
        f = min((PRIOR.get(k, PRIOR.get(k.rsplit("_", 1)[0], 1.0)) for k, _op, _v in b if k not in FIXED), default=1.0)
        best = max(best, min(f, ALWAYS))
    return best or ALWAYS


def wit_roll(wit: float) -> float:
    """The Wit check of a skill with `activate_lot`: max(1 - 90 / Wit, 20%)."""
    return min(1.0, max(0.2, 1 - 90 / wit)) if wit > 0 else 0.2


def points(sid: int, master) -> int:
    _grp, rarity = master.skill_group.get(sid, (0, 1))
    return GOLD_POINTS if rarity >= 2 else WHITE_POINTS


def race_context(course: tuple, season: int, weather: int, going: int) -> dict:
    """The fixed values of a race (course = master.course_sets row)."""
    track, metres, ground, turn = course
    return {"track_id": track, "distance_type": distance_type(metres), "ground_type": ground, "rotation": turn,
            "season": season, "weather": weather, "ground_condition": going,
            "is_basis_distance": int(metres % 400 == 0)}


# ---------------------------------------------------------------- the model

class Model:
    def __init__(self, data: dict | None, master):
        self.m = master
        data = data or {}
        self.pool: dict[str, list[dict]] = data.get("pool") or {}
        self.obs: dict[int, tuple[float, float, int]] = {int(k): tuple(v) for k, v in (data.get("skills") or {}).items()}
        self.races = int(data.get("races") or 0)

    def trigger_rate(self, sid: int) -> float:
        """The in-race trigger's chance once the race allows the skill, Wit roll excluded."""
        fired, rolls, _n = self.obs.get(sid, (0.0, 0.0, 0))
        return min(0.99, (fired + SMOOTH * prior(sid, self.m)) / (rolls + SMOOTH))

    def course_share(self, sid: int, slot: str, style: str, distance: str = "") -> float:
        """Share of the slot's TT courses where the skill can fire for this style."""
        pool = self.pool.get(slot) or [{"distance_type": DIST_ID.get(distance, 3), "ground_type": 2 if slot == "dirt" else 1}]
        st = STYLE_ID.get(style, 2)
        hits = sum(eligible(sid, {**c, "running_style": st}, self.m) for c in pool)
        base = {"running_style": st, "distance_type": pool[0].get("distance_type", 3),
                "ground_type": pool[0].get("ground_type", 1)}
        if hits == 0 and eligible(sid, base, self.m):
            return 0.5 / (len(pool) + 1)        # a course / season / weather the captured races never had
        return hits / len(pool)

    def rate(self, sid: int, slot: str, style: str, wit: float, distance: str = "") -> float:
        _pre, _c, lot = self.m.skill_trigger.get(sid, ("", "", True))
        share = self.course_share(sid, slot, style, distance)
        if not share:
            return 0.0
        return share * self.trigger_rate(sid) * (wit_roll(wit) if lot else 1.0)

    def expected_points(self, sid: int, slot: str, style: str, wit: float, distance: str = "") -> float:
        """Base TT points per race the skill is expected to earn (bonuses not included)."""
        return self.rate(sid, slot, style, wit, distance) * points(sid, self.m)


def data_path() -> Path:
    """data/tt_activation.json in the working folder (rebuilt from the player's captures), else
    the shipped one."""
    from .paths import ROOT
    own = ROOT / "data" / "tt_activation.json"
    return own if own.is_file() else DATA


def rates(cfg: dict | None = None) -> dict:
    """TT points per base point (1 + the bonuses) and per rating point, per session: config
    `skills.tt`, else runs/tt/summary.json, else TT_DEFAULTS."""
    from .paths import ROOT
    r, source = dict(TT_DEFAULTS), "defaults"
    try:
        sm = json.loads((ROOT / "runs" / "tt" / "summary.json").read_text(encoding="utf-8"))
        for k, src in (("opp_bonus", "opp_bonus_median"), ("support_bonus", "support_bonus_median")):
            if sm.get(src) is not None:
                r[k] = float(sm[src])
        if sm.get("points_per_1000_eval_per_session"):
            r["points_per_rating"] = float(sm["points_per_1000_eval_per_session"]) / 1000
        source = f"{sm.get('sessions', '?')} captured TT sessions"
    except (OSError, ValueError, TypeError):
        pass
    over = ((cfg or {}).get("skills") or {}).get("tt") or {}
    r.update({k: float(v) for k, v in over.items() if k in TT_DEFAULTS})
    if over:
        source = "config"
    r["per_base_point"] = 1 + r["opp_bonus"] + r["support_bonus"]
    r["source"] = source
    return r


_MODELS: dict = {}


def model(master=None, path: Path | None = None) -> Model:
    path = path or data_path()
    if master is None:
        from .parse import default_master
        master = default_master()
    key = (id(master), str(path), path.stat().st_mtime if path.is_file() else 0)
    if key not in _MODELS:
        data = None
        if path.is_file():
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                data = None
        _MODELS.clear()
        _MODELS[key] = Model(data, master)
    return _MODELS[key]


# ---------------------------------------------------------------- building the data (tools/build_tt_activation.py)

def observe(packets, master) -> dict:
    """The TT course pool and every skill's (activations, Wit-weighted chances, holders) from
    captured Team Trials races."""
    from .racelist import skill_events
    pool: dict[str, list[dict]] = {}
    obs: dict[int, list] = {}
    races = 0
    for p in packets:
        if p.kind != "R" or not isinstance(p.data, dict):
            continue
        d = p.data.get("data", p.data)
        if not isinstance(d, dict) or not d.get("race_result_array") or not d.get("race_start_params_array"):
            continue
        for st, rr in zip(d["race_start_params_array"], d["race_result_array"]):
            cs = master.instance_course.get(st.get("race_instance_id"))
            course = master.course_sets.get(cs)
            if course is None or not rr.get("race_scenario"):
                continue
            ctx = race_context(course, int(st.get("season") or 0), int(st.get("weather") or 0),
                               int(st.get("ground_condition") or 0))
            slot = "dirt" if course[2] == 2 else SLOT[ctx["distance_type"]]
            pool.setdefault(slot, []).append(ctx)
            fired = skill_events(rr["race_scenario"])
            races += 1
            for h in st.get("race_horse_data_array") or ():
                idx = int(h.get("frame_order") or 0) - 1
                hctx = {**ctx, "running_style": int(h.get("running_style") or 0)}
                roll = wit_roll(float(h.get("wiz") or 0))
                for sk in h.get("skill_array") or ():
                    sid = int(sk.get("skill_id") or 0)
                    if not sid or not eligible(sid, hctx, master):
                        continue
                    lot = master.skill_trigger.get(sid, ("", "", True))[2]
                    o = obs.setdefault(sid, [0, 0.0, 0])
                    o[0] += (idx, sid) in fired
                    o[1] += roll if lot else 1.0
                    o[2] += 1
    return {"races": races, "pool": pool,
            "skills": {str(s): [v[0], round(v[1], 3), v[2]] for s, v in sorted(obs.items())}}
