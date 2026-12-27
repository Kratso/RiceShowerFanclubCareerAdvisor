"""Match each inspiration roll to the six positions in the selected family."""
from functools import lru_cache

from .finish import describe_sparks
from .parse import default_master
from .skill_forecast import FamilyModel, union
from .skill_targets import known_family, rolls_left
from .spark_rating import APTITUDE_GROUPS
from .state import APTITUDE_LETTERS, DISTANCES

POSITIONS = (10, 11, 12, 20, 21, 22)
DISTANCE_NAMES = ("Sprint", "Mile", "Medium", "Long")


@lru_cache(maxsize=8)
def _labels(ids):
    return describe_sparks([{"factor_id": i} for i in ids], default_master())


def trigger_rate(group, stars, affinity):
    """Per-copy, per-event estimate. Unsupported special sparks get no estimate."""
    if stars not in (1, 2, 3):
        return None
    if group in APTITUDE_GROUPS.values():
        base = (.01, .03, .05)[stars - 1]
    elif 10000 < group < 20000:
        base = .01 * stars
    elif 20000 < group < 40000:
        base = .03 * stars
    elif group >= 100000:
        base = .05 * stars
    else:
        return None
    return min(1.0, base * affinity)


def _forecast(state, sparks, multipliers, distance):
    """At least one copy triggers. Only an A -> S step has a known conversion."""
    by_group = {}
    for spark in sparks:
        group, stars = divmod(spark["id"], 100)
        for pos in spark["positions"]:
            p = trigger_rate(group, stars, multipliers[pos])
            if p is not None:
                spark.setdefault("chances", {})[pos] = p
                by_group.setdefault(group, []).append(p)
    remaining = rolls_left(state)
    odds = {k: union(ps) for k, ps in by_group.items()}
    preview = dict(remaining=remaining, odds=odds)
    grade = APTITUDE_LETTERS.get(state.aptitudes.get(distance))
    if distance in DISTANCES and grade:
        index = DISTANCES.index(distance)
        target = dict(name=DISTANCE_NAMES[index], grade=grade, group=APTITUDE_GROUPS[distance])
        if grade == "A":
            p = odds.get(target["group"], 0)
            target.update(next=p, byEnd=union([p] * remaining))
        preview["distance"] = target
    return preview


def _sources(trainee, parents, tables):
    if not tables or not known_family(parents):
        return ()
    try:
        groups = tables["groups"]
        model = FamilyModel(tables)
        sides = [model.family(p) for p in parents]
        # A stale catalog must not interpret an unknown character as zero affinity.
        characters = {trainee // 100, *(cid // 100 for side in sides for cid, _, _ in side)}
        if any(c not in groups and str(c) not in groups for c in characters):
            return ()
        return model.sources(trainee, *sides)
    except (KeyError, TypeError, ValueError):
        return ()  # old or incomplete cached tables still allow showing recorded hits


def inspiration_panel(state, lineage, roster=(), *, parents=None, tables=None, distance=None, names=None):
    keys = lineage[1:] if lineage else (None, None)
    if parents is None:
        selected = {t["trained_chara_id"]: t for t in roster if t["trained_chara_id"] in keys}
        parents = [selected.get(k) for k in keys]
    available = set()
    multipliers = {}
    sources = (_sources(state.card_id, parents, tables)
               if lineage and lineage[0] == state.card_id and keys[0] != keys[1] else ())
    if sources:
        for pos, (_, factors, multiplier) in zip(POSITIONS, sources):
            available.update((pos, group * 100 + stars) for group, stars in factors.items())
            multipliers[pos] = multiplier
    else:
        for base, veteran in zip((10, 20), parents):
            if not veteran:
                continue
            members = {base: veteran}
            for gp in veteran.get("succession_chara_array", []):
                members[base + gp["position_id"] // 10] = gp
            for pos, member in members.items():
                available.update((pos, f["factor_id"]) for f in member.get("factor_info_array", []))

    # A missing or mismatched veteran makes the denominator unreliable.
    hits = set().union(*(roll for roll in state.inspirations.values() if roll))
    complete = len({pos for pos, _ in available}) == 6 and hits <= available
    pool = available | hits
    factors = {}
    for pos, fid in sorted(pool):
        factors.setdefault(fid, []).append(pos)
    sparks = [dict(s, positions=factors[s["id"]]) for s in _labels(tuple(factors))]
    for spark in sparks:
        if names and spark["name"] == f"spark {spark['id']}":
            group = spark["id"] // 100
            spark["name"] = names.get(group) or names.get(str(group)) or spark["name"]
            if group in APTITUDE_GROUPS.values():
                spark["color"] = "pink"
            elif group >= 100000:
                spark["color"] = "green"
            elif 1 <= group <= 5:
                spark["color"] = "blue"
    # Stat groups 1–5 are guaranteed even when the master database is unavailable.
    blue = {s["id"] for s in sparks if s["color"] == "blue" or 1 <= s["id"] // 100 <= 5}
    eligible = {(pos, fid) for pos, fid in pool if fid not in blue}
    rolls = []
    for turn in (31, 55):
        result = state.inspirations.get(turn)
        if result is not None:
            status = "confirmed"
        elif state.turn < turn:
            status = "upcoming"
        elif state.turn == turn and state.inspiration_active:
            status = "pending"
        else:
            status = "unrecorded"
        rolls.append(dict(status=status, hits=sorted(result or ()),
                          counted=len(eligible.intersection(result or ()))))
    panel = dict(active=state.inspiration_active, latest=int(55 in state.inspirations),
                 eligible=len(eligible) if complete else None,
                 total=len(pool) if complete else None, sparks=sparks, rolls=rolls)
    # A missing pink in an incomplete import cannot prove zero chance of S.
    if (complete and multipliers and rolls_left(state)
            and all(len(f.keys() & APTITUDE_GROUPS.values()) == 1 for _, f, _ in sources)):
        panel["preview"] = _forecast(state, sparks, multipliers, distance)
    return panel
