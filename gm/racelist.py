"""Milestone 6: which race to enter, and whether to retry a lost one.

Race entry. The race list opens on the client (home command 401) without a packet: the races
on offer come with the main turn (`race_condition_array`, `RunState.races_on_offer`). Each is
scored like the main turn's race option, per race:

* rewards: the stats and SP a won race of that grade brings, with the fixed events after it
  (measured in the recorded runs, x Race Bonus; `races.rewards`). `races.rewards_by_grade:
  false` goes back to `races.entry.grade_mult` x the flat `weights.race_base`;
* fit: the trainee's distance and ground aptitude for the course (`races.entry.fit`): a
  B-or-worse course mostly loses, and so mostly misses the rewards;
* expected fans across finishes while behind Team Trials unique skill pace;
* the trainee's secret events (gm.characters) and the run's result objectives for this race.

Continues. After a race the client gets the replay (`race_scenario`: base64 gzip
RaceSimulateData); the horse results hold every runner's finish. A loss offers a retry with an
alarm clock (`home_info.available_continue_num` left). Retry when the race decides something:
a career objective's required place, the Grand Masters final, a year-end race or a secret
event's win while a clock can be spared (`races.continues`).
"""
from __future__ import annotations

import base64
import copy
import gzip
import struct
from dataclasses import dataclass, field

from . import calendar as cal
from .state import Command, RunState

DEFAULT_ENTRY = {"grade_mult": {100: 1.0, 200: 0.75, 300: 0.6, 400: 0.45, 700: 0.3},
                 "fit": {8: 1.0, 7: 1.0, 6: 0.75, 5: 0.45, 4: 0.2, 3: 0.1, 2: 0.05, 1: 0.0},
                 "win_prob": 0.85}
DEFAULT_CONTINUES = {"reserve": 1, "secret_min": 2}
GROUND = {1: "turf", 2: "dirt"}
APT = "GFEDCBAS"

# Finish counts among 15 non-wins in docs/fan_rewards.csv. Their base payouts
# averaged 23.46% of first place, used when the finish table is unavailable.
NON_WIN_COUNTS = {2: 5, 3: 4, 4: 2, 6: 1, 8: 1, 12: 2}


def expected_fans(state: RunState, payouts: dict[int, int], fallback: int,
                  win_prob: float) -> tuple[float, float]:
    """Expected fans and winning fans for scoring only. The deadline planner
    uses RunState.projected_fans directly, without either empirical adjustment.
    """
    win = state.projected_fans(payouts.get(1, fallback))
    if all(place in payouts for place in NON_WIN_COUNTS):
        loss = sum(n * state.projected_fans(payouts[place]) for place, n in NON_WIN_COUNTS.items())
        loss /= sum(NON_WIN_COUNTS.values())
    else:
        loss = win * 0.2346
    p = max(0.0, min(1.0, win_prob))
    return 1.07 * (p * win + (1 - p) * loss), 1.07 * win


@dataclass
class RaceOption:
    program: int
    name: str
    grade: str
    distance: int
    ground: str
    fit: float
    value: float
    reasons: list[str] = field(default_factory=list)
    grade_id: int = 0
    bonuses: dict[str, float] = field(default_factory=dict)


def _sec(cfg: dict, key: str, default: dict) -> dict:
    out = copy.deepcopy(default)
    for k, v in ((cfg.get("races") or {}).get(key) or {}).items():
        out[k] = {int(a): b for a, b in v.items()} if isinstance(v, dict) else v
    return out


def course_fit(state: RunState, distance: int, ground: int, cfg: dict) -> tuple[float, str]:
    """Chance-like multiplier from the worse of the distance and ground aptitudes."""
    from .targets import distance_category as distance_key
    fit = _sec(cfg, "entry", DEFAULT_ENTRY)["fit"]
    d = state.aptitudes.get(distance_key(distance), 0)
    g = state.aptitudes.get(GROUND.get(ground, "turf"), 0)
    if not d or not g:
        return 1.0, ""
    worst = min(d, g)
    return float(fit.get(worst, 0.0)), f"{distance_key(distance)} {APT[d - 1]}, {GROUND.get(ground, '?')} {APT[g - 1]}"


def rank_races(state: RunState, cfg: dict) -> list[RaceOption]:
    """The optional races on offer this turn, best first (empty when none or no master.mdb)."""
    from . import characters as ch
    from . import evaluate as ev
    from .parse import default_master
    m = default_master()
    if not state.races_on_offer or not m.program_course or state.turn in state.objective_turns:
        return []
    e = _sec(cfg, "entry", DEFAULT_ENTRY)
    w = cfg.get("weights") or {}
    rc = cfg.get("races") or {}
    mult = ev.race_bonus_mult(state)
    scale = mult / (1 + rc.get("reference_race_bonus", 25) / 100) if mult else 1.0
    short = ev.fan_shortfall(state, cfg)
    objectives = ev.goal_objective_values(state, cfg)
    out = []
    for pid in sorted(state.races_on_offer):
        required = m.required_fans(pid)
        if state.fans < required:
            continue
        course = m.program_course.get(pid)
        info = m.career_program(pid)
        if not course or not info:
            continue
        name, dist, ground, fset = course
        grade = info[3]
        fit, apt = course_fit(state, dist, ground, cfg)
        p = fit * e["win_prob"]
        bd, why = {}, []
        if rc.get("rewards_by_grade", True):
            bd["race"] = ev.race_reward_value(state, cfg, grade=grade)[0] * fit
        else:
            bd["race"] = w.get("race_base", 30) * scale * e["grade_mult"].get(grade, 0.3) * fit
        if apt:
            why.append(apt + ("" if fit >= 1 else f": {fit:.0%} of the rewards expected"))
        fans, win_fans = expected_fans(state, m.fan_counts.get(fset, {}), rc.get("fans_per_race", 0), p)
        if required:
            why.append(f"{required:,} fans required ({state.fans:,} now)")
        if win_fans:
            bonus = f" with +{state.fan_bonus}% Fan Bonus" if state.fan_bonus else ""
            gap = f" ({short:,.0f} behind TT unique skill pace)" if short > 0 else ""
            why.append(f"≈{fans:,.0f} fans expected, ≈{win_fans:,.0f} for 1st{bonus}{gap}")
        if short > 0 and fans:
            bd["fans"] = min(fans, short) / 1000 * rc.get("fan_value_per_1000", 0)
        one = copy.copy(state)
        one.races_on_offer = frozenset({pid})
        cmd = Command(id="race", kind="race")
        sv, sr = ch.race_secret_value(cmd, one, cfg)
        if sv:
            bd["secret"] = sv * (fit if fit < 1 else 1.0)
            why += sr
        gv, gr = objectives.get(pid, (0.0, []))
        if gv:
            bd["objective_goal"] = gv * fit
            why += gr
        out.append(RaceOption(pid, name, ev.GRADE_NAMES.get(grade, str(grade)), dist,
                              GROUND.get(ground, "?"), fit, round(sum(bd.values()), 1), why, grade,
                              {k: v for k, v in bd.items() if k != "race"}))
    return sorted(out, key=lambda r: r.value, reverse=True)


# ---------------------------------------------------------------- race results and continues

def finish_orders(scenario_b64: str) -> list[int]:
    """1-based finish of every runner, by horse index (= frame_order - 1), from a race replay
    (RaceSimulateData: header, frames, then one horse-result record per runner that starts
    with its 0-based finish order)."""
    raw = gzip.decompress(base64.b64decode(scenario_b64))
    o = 0
    (hdr,) = struct.unpack_from("<i", raw, o)
    o += 4 + hdr
    _dmax, horses, _hf, hr_size, pad1, frames, frame_size = struct.unpack_from("<fiiiiii", raw, o)
    o += 28 + pad1 + frames * frame_size
    (pad2,) = struct.unpack_from("<i", raw, o)
    o += 4 + pad2
    out = []
    for _ in range(horses):
        out.append(struct.unpack_from("<i", raw, o)[0] + 1)
        o += hr_size
    return out


def skill_events(scenario_b64: str) -> set[tuple[int, int]]:
    """(horse index, skill id) of every skill activation in a race replay: the event list after
    the horse results (each event: int16 size, float time, int8 type, int8 param count, int32
    params; type 3 = a skill, params[0] = horse index, params[1] = skill id). Checked against
    Team Trials score lines: the white / gold counts match per runner."""
    raw = gzip.decompress(base64.b64decode(scenario_b64))
    o = 0
    (hdr,) = struct.unpack_from("<i", raw, o)
    o += 4 + hdr
    _dmax, horses, _hf, hr_size, pad1, frames, frame_size = struct.unpack_from("<fiiiiii", raw, o)
    o += 28 + pad1 + frames * frame_size
    (pad2,) = struct.unpack_from("<i", raw, o)
    o += 4 + pad2 + horses * hr_size
    (pad3,) = struct.unpack_from("<i", raw, o)
    o += 4 + pad3
    (count,) = struct.unpack_from("<i", raw, o)
    o += 4
    out = set()
    for _ in range(count):
        (size,) = struct.unpack_from("<h", raw, o)
        _t, typ, n = struct.unpack_from("<fbb", raw, o + 2)
        if typ == 3 and n >= 2:
            horse, skill = struct.unpack_from("<2i", raw, o + 8)
            out.add((horse, skill))
        o += 2 + size
    return out


@dataclass
class RaceResult:
    program: int
    finish: int           # 1 = won
    runners: int


def race_result(data: dict) -> RaceResult | None:
    """The trainee's result in a response that carries a race replay (a career race's result,
    or a scenario race's in `venus_data_set`). The trainee is the runner with a career id
    (`single_mode_chara_id`) and no trained-chara id; the rest are NPCs."""
    v = data.get("venus_data_set") if isinstance(data.get("venus_data_set"), dict) else {}
    # On reconnect the outer start list can belong to an earlier career race
    # while only the nested scenario race has a replay. Frame numbers are local.
    race = data if data.get("race_scenario") and data.get("race_start_info") else v
    scenario = race.get("race_scenario")
    start = race.get("race_start_info")
    if not scenario or not isinstance(start, dict):
        return None
    me = [h for h in start.get("race_horse_data") or ()
          if isinstance(h, dict) and h.get("single_mode_chara_id") and not h.get("trained_chara_id")]
    if len(me) != 1:
        return None
    try:
        orders = finish_orders(scenario)
        frame = me[0].get("frame_order")
        if not isinstance(frame, int) or not 1 <= frame <= len(orders):
            return None
        finish = orders[frame - 1]
    except (ValueError, struct.error, IndexError, KeyError, OSError, EOFError):
        return None
    return RaceResult(int(start.get("program_id") or 0), finish, len(orders))


def continue_advice(state: RunState, res: RaceResult, cfg: dict) -> tuple[bool, str] | None:
    """(retry?, why) for a lost race; None when it was won."""
    from . import characters as ch
    from .parse import default_master
    if res.finish <= 1:
        return None
    c = _sec(cfg, "continues", DEFAULT_CONTINUES)
    left = state.continues_left
    m = default_master()
    name = (m.program_course.get(res.program) or (f"race {res.program}",))[0]
    head = f"{_ord(res.finish)} of {res.runners} in {name}"
    if left is not None and left <= 0:
        return False, f"{head}: no continues left"
    n = "?" if left is None else left
    scenario = m.available and m.career_program(res.program) is None   # year-end / Grand Masters races
    spare = left is None or left > c["reserve"]
    if scenario and state.turn >= cal.GM_TURN:
        return True, f"{head}: the Grand Masters final, the biggest race of the run ({n} left)"
    obj = state.objective_places.get(state.turn)
    if obj and obj[1] and res.finish > obj[1] and res.program in (obj[0], m.program_base.get(res.program)):
        return True, f"{head}: the objective needs top {obj[1]}, missing it ends the career ({n} continue(s) left)"
    if scenario or (not m.available and state.turn in (cal.GROWTH_RACE_TURN, cal.WBC_TURN, cal.SWBC_TURN)):
        if spare:
            return True, f"{head}: year-end race rewards depend on the finish ({n} left, {c['reserve']} kept for the final)"
        return False, f"{head}: keep the last continue(s) for the Grand Masters final"
    e = ch.entry(state, cfg)
    if e:
        for se in e.get("secret_events") or ():
            reqs = (se.get("win_all") or []) + (se.get("win_count") or [])
            if any(r["turn"] == state.turn for r in reqs) and ch._possible(e, se["name"], state) is not False:
                if left is None or left >= c["secret_min"]:
                    return True, f"{head}: secret event “{se['name']}” needs this win ({n} left)"
                return False, f"{head}: “{se['name']}” needs it, but keep the last continue for the final"
    return False, f"{head}: nothing rides on the finish, keep the continue"


def _ord(n: int) -> str:
    return f"{n}{'th' if 10 <= n % 100 <= 20 else {1: 'st', 2: 'nd', 3: 'rd'}.get(n % 10, 'th')}"
