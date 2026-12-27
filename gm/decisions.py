"""Read-only explanations of the current board. Never feed these back into the scorer."""
from __future__ import annotations

from dataclasses import replace
from functools import lru_cache

from . import lookahead
from .evaluate import Recommendation, future_mix
from .mechanics import Color, Fragment, fragments_awarded, wisdom_color_probs
from .state import STATS, RunState
from .targets import race_gains


def drop_count(state: RunState, r: Recommendation) -> int:
    """Visible drops on success. A possible Progenitors bonus isn't guaranteed."""
    c = r.command
    if (not c.enabled or not c.fragment or c.fail_rate >= 1 or r.absorb or r.hold
            or state.wisdom_ready or state.absorbed_this_turn or state.activated_wisdom):
        return 0
    return fragments_awarded(len(state.tree), 2 if c.objective else min(c.fragment.count, 2))


@lru_cache(maxsize=512)
def _odds(colours, mix):
    # Several commands can give the same colours. Only colour, order and the
    # configured future distribution affect the enumeration, never the trainee.
    return wisdom_color_probs(colours, dict(mix))


def preview(state: RunState, r: Recommendation, cfg: dict):
    n = drop_count(state, r)
    if n <= 0:
        return None
    icon = r.command.fragment
    tree = state.tree + [Fragment(icon.color, icon.type)] * n
    probs = _odds(tuple(f.color for f in tree), tuple(future_mix(cfg).items()))
    return replace(state, tree=tree), probs


def _edge(state, cfg, a, b, race):
    """The clearest concrete advantage of a over b, short enough for the pick line."""
    c, other = a.command, b.command
    if a.hold != b.hold and (a.absorb or b.absorb):
        if a.hold:
            return f"saves Wisdom for T{state.turn + a.wait}" if a.wait else "saves Wisdom"
        if a.absorb != Color.RED:
            return f"uses {a.absorb.value.title()} now"

    energy = lookahead.energy_after(a, state, cfg) - lookahead.energy_after(b, state, cfg)
    estimate = "" if c.kind == other.kind == "train" else "~"
    if energy >= 15:
        return f"{estimate}{energy} more energy"
    if other.fail_rate - c.fail_rate >= .05 and c.kind == "train":
        return f"{c.fail_rate:.0%} vs {other.fail_rate:.0%} fail"
    n, m = drop_count(state, a), drop_count(state, b)
    fragment = f"{n} {c.fragment.color.value.title()} fragment{'s' if n > 1 else ''}" if n else ""
    if n and (n > m or (n == m and c.fragment.color != other.fragment.color)):
        return fragment
    if c.kind == "race" and other.kind != "race" and not c.objective and race and race.grade_id:
        # Match the SP estimate for the suggested entry, including course fit.
        sp = round(race_gains(state, cfg, grade=race.grade_id)[1] * race.fit)
        if sp > 0 and (cfg.get("races") or {}).get("rewards_by_grade", True):
            return f"~{sp} SP ({race.grade})"
    if c.kind == "train" and c.fail_rate < 1:
        gains = {s: c.gains.get(s, 0) - other.gains.get(s, 0) for s in STATS}
        stat = max(gains, key=gains.get)
        if gains[stat] > 0:
            return f"{gains[stat]} more {stat.title()}" if other.kind == "train" else f"+{c.gains[stat]} {stat.title()}"
    if c.sp > other.sp and c.fail_rate < 1:
        return f"{c.sp - other.sp} more SP" if other.kind == c.kind else f"+{c.sp} SP"
    if energy > 0:
        return f"{estimate}{energy} more energy"
    if a.absorb and b.hold:
        return f"uses {a.absorb.value.title()} now"
    if c.kind == "infirmary":
        return "can cure a condition"
    if c.kind == "outing" and a.breakdown.get("mood", 0) > 0:
        return "improves mood"
    if c.id == "outing:goddess":
        return "advances outings"
    if 0 < n < m:
        return fragment
    if c.kind == "train" and any(s.has_hint for s in c.supports) and not any(s.has_hint for s in other.supports):
        return "skill hint"
    return ""


def comparison(state: RunState, ranked, cfg: dict, race=None) -> list[dict] | None:
    """Both sides in rank order, including a split between using and holding Wisdom."""
    a, b = ranked[:2]
    sides = []
    for r, other in ((a, b), (b, a)):
        name = r.command.id.split(":")[0].capitalize()
        if r.hold != other.hold:
            name = ("Hold" if r.hold else "Absorb") + (" + " + name if a.command.id != b.command.id else "")
        elif r.command.id == "outing:goddess":
            name = "Goddess outing"
        sides.append({"name": name, "edge": _edge(state, cfg, r, other, race)})
    if sides[0]["name"] == sides[1]["name"] or not any(s["edge"] for s in sides):
        return None
    return sides
