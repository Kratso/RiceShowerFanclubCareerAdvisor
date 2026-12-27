"""Inputs for the next spark roll, independent of the selected preset.

Star bands follow the community tables in https://uma.guide/guides/sparks.
Skill creation and all candidate point values share the advisor's parent model.
"""
from . import spark_rating
from .parse import default_master
from .skill_targets import known_family
from .skills import ParentGoal, held_tiers
from .spark_rating import APTITUDE_GROUPS
from .state import STATS

LOW = (.90, .10, 0)
MID = (.45, .50, .05)
HIGH = (.20, .70, .10)
UE = (.175, .70, .125)


def blue_stars(value):
    return LOW if value < 600 else MID if value < 1100 else HIGH


def white_stars(score):
    if not score or score < 0:
        return None
    return MID if score < 17500 else HIGH if score < 28800 else UE


def forecast(state, rank_score, lineage, parents, offers, master=None):
    """Offer comparison stays available even if a safe probability estimate isn't."""
    missing = "Final training data incomplete"
    if (not lineage or not state or state.card_id != lineage[0] or not state.run_id
            or not (state.final_phase or state.turn == 78) or not state.learned_skills
            or any(state.stats.get(k, 0) <= 0 for k in STATS)
            or any(state.aptitudes.get(k) not in range(1, 9) for k in APTITUDE_GROUPS)):
        return dict(reason=missing)
    if (lineage[1] == lineage[2] or not known_family(parents)
            or not all(v.get("factor_info_array") for p in parents for v in (p, *p["succession_chara_array"]))):
        return dict(reason="Family sparks incomplete")
    stars = white_stars(rank_score)
    if stars is None:
        return dict(reason="No verified star odds for this rank")
    m = master or default_master()
    if not m.skill_spark:
        return dict(reason="Skill catalog unavailable")

    goal = ParentGoal({"parent_goal": {"parents": parents}}, m)
    creation = {}
    for sid in held_tiers(state, m):
        key = goal.key(sid)
        if key is not None:
            creation[key] = max(creation.get(key, 0), goal.chance(sid))

    pink = [group for k, group in APTITUDE_GROUPS.items() if state.aptitudes[k] >= 7]
    blue = {i: blue_stars(state.stats[k]) for i, k in enumerate(STATS, 1)}
    # The green identity, if present, is fixed across rolls. A learned skill
    # missing from the final packet is evidence that the shop snapshot is stale.
    conflict = dict(reason="Final build and offered sparks differ")
    if not offers or not pink:
        return conflict
    green = state.card_id if state.card_id in offers[0]["own"] else None
    for offer in offers:
        own = offer["own"]
        blues = blue.keys() & own.keys()
        pinks = set(APTITUDE_GROUPS.values()) & own.keys()
        if (len(blues) != 1 or len(pinks) != 1 or not pinks.issubset(pink)
                or {k for k in own if k >= 100000} != ({green} if green else set())
                or any(20000 < k < 30000 and k - 20000 not in creation for k in own)
                or any(n not in (1, 2, 3) for n in own.values())
                or any(not blue[k][own[k] - 1] for k in blues)):
            return conflict

    # A target can score even when the new veteran doesn't roll it, thanks to
    # her own parents. Include the baseline, and count a higher tier only once.
    parents_only = [{}, *goal.parents]
    white = {}
    for key in m.spark_skills:
        p = creation.get(key, 0)
        base = spark_rating.chance(parents_only, key)
        if base or p:
            points = [base]
            if p:
                points += [spark_rating.chance([{key: n}, *goal.parents], key) for n in (1, 2, 3)]
            white[key] = dict(chance=p, points=points)
    return dict(blue=blue, pink=pink, pinkStars=HIGH, green=green, stars=stars, white=white)
