"""Match each inspiration roll to the six positions in the selected family."""
from functools import lru_cache

from .finish import describe_sparks
from .parse import default_master


@lru_cache(maxsize=8)
def _labels(ids):
    return describe_sparks([{"factor_id": i} for i in ids], default_master())


def inspiration_panel(state, lineage, roster):
    parents = lineage[1:] if lineage else (None, None)
    selected = {t["trained_chara_id"]: t for t in roster if t["trained_chara_id"] in parents}
    available = set()
    for base, key in zip((10, 20), parents):
        veteran = selected.get(key, {})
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
    return dict(active=state.inspiration_active, latest=int(55 in state.inspirations),
                eligible=len(eligible) if complete else None,
                total=len(pool) if complete else None, sparks=sparks, rolls=rolls)
