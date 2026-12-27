"""Team Trials sessions from the captures: what rating buys in TT, measured as you play.

One session = the opponents offered (`opponent_info_array`: strength 1-3, evaluation), the one
picked (`opponent_info_copy`), and the 5 races (`race_start_params_array` + `race_result_array`
in one response). Per race, our runners (team_id 1; 2 = the opponent, 0 = NPCs) carry a
`score_array`: per master.mdb `team_stadium_raw_score` id, a count, the points and the bonuses
(`team_stadium_score_bonus`: 2 = opponent, 8 = support cards).

Kept: evaluations, strengths, scores, placements, activation counts, our runners' card, style,
grade and estimated rating. Not kept: opponents' names, viewer ids or anything else about them.

The questions it answers, better with every session captured (docs/sp_optimizer_exploration.md):
- how the opponent bonus grows with the opponent's evaluation;
- how far above / below our own evaluation the offered opponents are, per strength;
- what a session scores, against our evaluation.
"""
from __future__ import annotations

import hashlib
import statistics
from dataclasses import asdict, dataclass, field

OWN_TEAM = 1
OPPONENT_BONUS, SUPPORT_BONUS = 2, 8
GOLD, WHITE = 56, 57                    # team_stadium_raw_score ids: skill activations
UNIQUE = range(26, 56)                  # unique skill activations, by level and stars
PLACEMENT = range(60, 72)               # 1st .. 12th
DISTANCE = {1: "sprint", 2: "mile", 3: "medium", 4: "long", 5: "dirt"}
_HORSE_STATS = {"speed": "speed", "stamina": "stamina", "power": "pow", "guts": "guts", "wiz": "wiz"}


@dataclass
class Runner:
    card_id: int
    distance: str
    style: int
    grade: int                     # final_grade (gm.finish.grade)
    rating: int | None             # gm.rating.estimate from the race's horse data
    finish: int
    gold: int = 0
    white: int = 0
    unique: int = 0
    skill_base: int = 0            # activation points before bonuses
    base: int = 0                  # every score line before bonuses
    score: int = 0                 # with bonuses
    placement_base: int = 0


@dataclass
class Session:
    at: int                        # capture timestamp (ns)
    self_eval: int
    opp_eval: int
    opp_strength: int | None
    offered: list = field(default_factory=list)      # [(strength, evaluation)]
    opp_bonus: float | None = None                   # the opponent bonus actually applied, 1.8 = +180%
    support_bonus: float | None = None
    wins: int = 0
    team_score: int = 0                              # the last race's team_total_score
    runners: list = field(default_factory=list)

    def to_json(self) -> dict:
        return asdict(self)


def _data(p):
    return p.data.get("data", p.data) if p.kind == "R" and isinstance(p.data, dict) else p.data


def _rating(h: dict, master) -> int | None:
    from .rating import estimate
    chara = {k: h.get(src) or 0 for k, src in _HORSE_STATS.items()}
    chara.update({k: v for k, v in h.items() if k.startswith("proper_")})
    chara["skill_array"] = h.get("skill_array") or []
    try:
        return estimate(chara, master)
    except Exception:          # noqa: BLE001
        return None


def replay_key(scene):
    """Correlate a Trials score sheet and a loaded replay without account or runner IDs."""
    if isinstance(scene, str):
        scene = scene.encode()
    if isinstance(scene, bytes) and scene:
        return hashlib.blake2s(scene, digest_size=16).hexdigest()
    return None


def round_start(starts, result, index):
    """Match a TT race by round, falling back to packet order for older responses."""
    if not isinstance(starts, list) or not isinstance(result, dict):
        return None
    number = result.get("round")
    if number is not None and any(isinstance(s, dict) and "round" in s for s in starts):
        matches = [s for s in starts if isinstance(s, dict) and s.get("round") == number]
        return matches[0] if len(matches) == 1 else None
    if index < len(starts) and isinstance(starts[index], dict):
        return starts[index]
    return None


def score_runner(h, c, dist, master=None, *, opp=None, sup=None):
    """Read the game's line items once for both the offline log and Race Watch."""
    r = Runner(int(h.get("card_id") or 0), dist, int(h.get("running_style") or 0),
               int(h.get("final_grade") or 0), _rating(h, master) if master is not None else None,
               int(c.get("finish_order") or 0))
    for line in c.get("score_array") or ():
        sid, n = line.get("raw_score_id"), int(line.get("num") or 0)
        bonus = sum(int(b.get("bonus_score") or 0) for b in line.get("bonus_array") or ())
        base = int(line.get("score") or 0) - bonus
        r.score += int(line.get("score") or 0)
        r.base += base
        if sid == GOLD:
            r.gold += n
        elif sid == WHITE:
            r.white += n
        elif sid in UNIQUE:
            r.unique += n
        if sid == GOLD or sid == WHITE or sid in UNIQUE:
            r.skill_base += base
        if sid in PLACEMENT:
            r.placement_base += base
        if opp is None or sup is None:
            continue
        for b in line.get("bonus_array") or ():
            if base > 0 and b.get("score_bonus_id") == OPPONENT_BONUS:
                opp.append(int(b.get("bonus_score") or 0) / base)
            elif base > 0 and b.get("score_bonus_id") == SUPPORT_BONUS:
                sup.append(int(b.get("bonus_score") or 0) / base)
    return r


def _session(d: dict, at: int, offered, picked, master) -> Session | None:
    starts, results = d.get("race_start_params_array") or [], d.get("race_result_array") or []
    if not starts or not results:
        return None
    s0 = starts[0]
    s = Session(at, int(s0.get("self_evaluate") or 0), int(s0.get("opponent_evaluate") or 0),
                picked, list(offered or []))
    opp, sup = [], []
    for i, rr in enumerate(results):
        st = round_start(starts, rr, i)
        if st is None:
            continue
        horses = {h.get("frame_order"): h for h in st.get("race_horse_data_array") or ()}
        s.wins += rr.get("win_type") == 1
        s.team_score = max(s.team_score, int(rr.get("team_total_score") or 0))
        dist = DISTANCE.get(rr.get("distance_type"), "?")
        for c in rr.get("chara_result_array") or ():
            if c.get("team_id") != OWN_TEAM:
                continue
            h = horses.get(c.get("frame_order")) or {}
            s.runners.append(score_runner(h, c, dist, master, opp=opp, sup=sup))
    s.opp_bonus = round(statistics.median(opp), 4) if opp else None
    s.support_bonus = round(statistics.median(sup), 4) if sup else None
    return s


def sessions(packets, master=None) -> list[Session]:
    """Every Team Trials session in a capture, in order."""
    out, offered, picked = [], None, None
    for p in packets:
        d = _data(p)
        if not isinstance(d, dict):
            continue
        if isinstance(d.get("opponent_info_array"), list):
            offered = [(int(o.get("strength") or 0), int(o.get("evaluation_point") or 0))
                       for o in d["opponent_info_array"] if isinstance(o, dict)]
        if isinstance(d.get("opponent_info_copy"), dict):
            picked = int(d["opponent_info_copy"].get("strength") or 0) or None
        if p.kind == "R" and d.get("race_result_array") and d.get("race_start_params_array"):
            s = _session(d, p.ns, offered, picked, master)
            if s is not None:
                out.append(s)
            offered = picked = None
    return out


def fit(xs, ys) -> tuple[float, float] | None:
    """Least-squares line y = a + b·x; None with fewer than 2 distinct x."""
    if len(set(xs)) < 2:
        return None
    mx, my = statistics.mean(xs), statistics.mean(ys)
    b = sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / sum((x - mx) ** 2 for x in xs)
    return my - b * mx, b


def summary(ss: list[Session]) -> dict:
    """What the sessions say so far: the bonus per 1,000 opponent evaluation, the offered
    opponents relative to our evaluation, and the session score against our evaluation."""
    with_bonus = [s for s in ss if s.opp_bonus is not None]
    bonus = fit([s.opp_eval for s in with_bonus], [s.opp_bonus for s in with_bonus])
    gaps: dict[int, list[int]] = {}
    for s in ss:
        for strength, ev in s.offered:
            gaps.setdefault(strength, []).append(ev - s.self_eval)
    score = fit([s.self_eval for s in ss], [s.team_score for s in ss])
    runners = [r for s in ss for r in s.runners]
    return {
        "sessions": len(ss),
        "self_evals": sorted({s.self_eval for s in ss}),
        "bonus_per_1000_opp_eval": None if bonus is None else round(bonus[1] * 1000, 4),
        "offered_gap": {k: {"mean": round(statistics.mean(v)), "min": min(v), "max": max(v), "n": len(v)}
                        for k, v in sorted(gaps.items())},
        "score_per_1000_self_eval": None if score is None else round(score[1] * 1000),
        "opp_bonus_median": None if not with_bonus else round(statistics.median(s.opp_bonus for s in with_bonus), 4),
        "support_bonus_median": None if not [s for s in ss if s.support_bonus is not None] else
            round(statistics.median(s.support_bonus for s in ss if s.support_bonus is not None), 4),
        "activations_per_runner": None if not runners else {
            "gold": round(statistics.mean(r.gold for r in runners), 2),
            "white": round(statistics.mean(r.white for r in runners), 2),
            "unique": round(statistics.mean(r.unique for r in runners), 2)},
        "skill_share_of_base": None if not runners or not sum(r.base for r in runners) else
            round(sum(r.skill_base for r in runners) / sum(r.base for r in runners), 3),
    }
