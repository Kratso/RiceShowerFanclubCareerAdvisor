"""Blue and pink sparks of a finished career: roll odds, which spark to designate, what rerolls add.

Two features Global doesn't have yet (JP names; sources in docs/future_sparks.md):
- spark selection (因子指定): before completing the career, one blue or pink spark is designated and
  is then sure to be the one rolled. Pinks need aptitude A or better.
- extra rerolls (因子再獲得パス): JP allows 3 per career, so 4 rolls to choose from. Global allows 1.
  The packets carry the count (`lottery_remain_num`), so nothing here assumes a number.

White and unique sparks don't depend on either choice and are left out. A "score" is the colour
part of the preset rating (web/presets.html `rate`), or None when a required colour is missing.
"""
from __future__ import annotations

from .state import RunState

BLUE = {"speed": 1, "stamina": 2, "power": 3, "guts": 4, "wit": 5}          # factor_id // 100
PINK = {"turf": 11, "dirt": 12, "nige": 21, "senko": 22, "sashi": 23, "oikomi": 24,
        "short": 31, "mile": 32, "middle": 33, "long": 34}
A_RANK = 7
# Odds of 1 / 2 / 3 stars. Fan statistics over 22,411 careers (umamusustation.com, 2021); our 36
# recorded rolls agree. VERIFY: that designating a spark leaves them unchanged.
PINK_STARS = (0.195, 0.704, 0.101)
BLUE_STARS = ((1100, (0.202, 0.692, 0.106)), (600, (0.490, 0.452, 0.058)), (0, (0.902, 0.098, 0.0)))


def trainee_of(state: RunState) -> dict:
    """What the rolls depend on: final stats (the ending events still to come included) and
    aptitudes. A gain counts half past 1200, which changes no odds."""
    return {"stats": {k: v + state.ending_stats_left for k, v in state.stats.items()},
            "aptitudes": dict(state.aptitudes)}


def blue_stars(stat: float) -> tuple:
    return next(odds for floor, odds in BLUE_STARS if stat >= floor)


def pinks(trainee: dict) -> list[int]:
    """The pink sparks she can roll: every aptitude at A or better, equally likely."""
    return [k for a, k in PINK.items() if trainee["aptitudes"].get(a, 0) >= A_RANK]


def _part(preset: dict, color: str, key: int | None, stars: int) -> float | None:
    hit = key in preset[color] and stars >= preset.get(color + "Min", 1)
    if not hit:
        return None if preset[color + "Mode"] == "Require" else 0.0
    return stars * preset[color + "Weight"] / 300


def score(preset: dict, blue: tuple, pink: tuple) -> float | None:
    """Colour score of one roll; `blue` and `pink` are (key, stars)."""
    parts = [_part(preset, "blue", *blue), _part(preset, "pink", *pink)]
    return None if None in parts else sum(parts)


def offer_score(preset: dict, factor_ids) -> float | None:
    """Colour score of a rolled set (factor ids)."""
    got = {"blue": (None, 0), "pink": (None, 0)}
    for f in factor_ids:
        key, stars = divmod(f, 100)
        if key in BLUE.values():
            got["blue"] = key, stars
        elif key in PINK.values():
            got["pink"] = key, stars
    return score(preset, got["blue"], got["pink"])


def distribution(preset: dict, trainee: dict, designated=()) -> dict:
    """{colour score or None: chance} of one roll, with the `designated` spark keys guaranteed."""
    def rolls(pool, stars_of):
        pool = [k for k in pool if k in designated] or pool
        return [((k, n), p / len(pool)) for k in pool for n, p in enumerate(stars_of(k), 1)] or [((None, 0), 1.0)]
    stat = {k: trainee["stats"].get(name, 0) for name, k in BLUE.items()}
    out: dict = {}
    for b, pb in rolls(list(BLUE.values()), lambda k: blue_stars(stat[k])):
        for r, pr in rolls(pinks(trainee), lambda k: PINK_STARS):
            s = score(preset, b, r)
            out[s] = out.get(s, 0.0) + pb * pr
    return out


def outlook(dist: dict, rolls: int) -> dict:
    """The best of `rolls` rolls: chance one meets the required colours, and its expected colour
    score (0 when none does)."""
    below = dist.get(None, 0.0)
    ok, value = 1 - below ** rolls, 0.0
    for s in sorted(k for k in dist if k is not None):
        value += s * ((below + dist[s]) ** rolls - below ** rolls)
        below += dist[s]
    return {"ok": ok, "value": value}


def wants_colors(preset: dict | None) -> bool:
    """The preset tells the blue / pink sparks apart (Loopa presets only list skills)."""
    return bool(preset) and any(preset[c] and (preset[c + "Mode"] == "Require" or preset[c + "Weight"])
                                for c in ("blue", "pink"))


def recommend(preset: dict | None, trainee: dict, rolls: int, picks: int = 1) -> dict | None:
    """Which spark to designate, best first: the chance that one of `rolls` rolls meets the preset's
    required colours, then the expected colour score. `picks` 2 = a blue and a pink together."""
    if not wants_colors(preset) or not trainee["aptitudes"]:
        return None
    blue, pink = [(k,) for k in BLUE.values()], [(k,) for k in pinks(trainee)]
    options = [b + r for b in blue for r in pink] or blue if picks > 1 else blue + pink
    rows = [dict(sparks=list(o), **outlook(distribution(preset, trainee, o), rolls)) for o in options]
    base = outlook(distribution(preset, trainee), rolls)
    key = lambda r: (round(r["ok"], 9), round(r["value"], 9))       # noqa: E731
    rows = sorted((r for r in rows if key(r) > key(base)), key=key, reverse=True)
    return {"rolls": rolls, "required": "Require" in (preset["blueMode"], preset["pinkMode"]),
            "options": rows[:3], "base": base}


def reroll(preset: dict | None, trainee: dict | None, offers, left: int) -> dict | None:
    """Chance that the `left` rerolls beat the best colours among the sets already on offer.
    Assumes nothing was designated: the packets seen so far can't tell."""
    if not left or not trainee or not trainee["aptitudes"] or not wants_colors(preset):
        return None
    scores = [offer_score(preset, [f["factor_id"] for f in o["factor_info_array"]]) for o in offers]
    best = max((s for s in scores if s is not None), default=None)
    better = sum(p for s, p in distribution(preset, trainee).items()
                 if s is not None and (best is None or s > best + 1e-9))
    return {"better": 1 - (1 - better) ** left, "qualified": best is not None}
