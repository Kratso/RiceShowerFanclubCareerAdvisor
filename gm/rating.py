"""The trainee's rating (rank_score), estimated from its stats, skills and aptitudes.

For careers whose end-of-career screen wasn't captured: the report estimates the rating from
the last captured turn instead (gm.report). The formula was fitted on 192 finished trainees
listed in the end screens of the captures (held-out error ≈ 10 points, worst ≈ 55):

- stats: each point is worth the slope of its 50-point block (`SLOPES`, rising with the
  value), summed over the five stats. Blocks 0-349 are the community table (every stat passes
  them, so only their sum is fitted); the rest are fitted. Past the table the last slope holds.
- skills: `skill_data.grade_value`, times the best aptitude among the distances / styles the
  skill's conditions name (S/A ×1.1, B/C ×0.9, D-F ×0.8, G ×0.7; a skill with none ×1).
- the unique skill (rarity 3+, id < 200000): 170 per level.

`chara` is a dict with the game's field names, as both `chara_info` (a career turn) and
`trained_chara` (the end screen) carry them: speed ... wiz, proper_*, skill_array.
"""
from __future__ import annotations

from .master import Master

BLOCK = 50
SLOPES = (0.5, 0.8, 1.0, 1.3, 1.6, 1.8, 2.1, 2.41, 2.66, 2.69, 3.04, 2.98, 3.06, 3.35, 3.4, 3.45,
          3.95, 4.1, 4.13, 4.49, 5.04, 5.51, 6.65, 6.8, 8.05, 8.76, 9.49, 10.24, 10.57, 11.25,
          12.56, 12.52, 13.18, 14.7, 16.23, 17.75)
STATS = ("speed", "stamina", "power", "guts", "wiz")
APTITUDE_MULT = {8: 1.1, 7: 1.1, 6: 0.9, 5: 0.9, 4: 0.8, 3: 0.8, 2: 0.8, 1: 0.7}   # 1 = G .. 8 = S
UNIQUE_PER_LEVEL = 170


def stat_points(value: int) -> float:
    v, pts = max(int(value), 0), 0.0
    for b, slope in enumerate(SLOPES):
        pts += slope * min(max(v - b * BLOCK, 0), BLOCK)
    return pts + SLOPES[-1] * max(v - len(SLOPES) * BLOCK, 0)


def skill_points(skill_id: int, level: int, chara: dict, master: Master) -> float:
    _, rarity = master.skill_group.get(skill_id, (0, 1))
    if rarity >= 3 and skill_id < 200000:
        return UNIQUE_PER_LEVEL * max(level, 1)
    mult = 1.0
    tags = master.skill_tags.get(skill_id)
    if tags is not None:
        apts = [chara.get(f"proper_distance_{d}") for d in tags.distances] + \
               [chara.get(f"proper_running_style_{s}") for s in tags.styles]
        apts = [APTITUDE_MULT[a] for a in apts if a in APTITUDE_MULT]
        if apts:
            mult = max(apts)
    return master.skill_grade.get(skill_id, 0) * mult


def estimate(chara: dict, master: Master) -> int | None:
    """The estimated rating, or None without master.mdb's skill values."""
    if not master.skill_grade:
        return None
    pts = sum(stat_points(chara.get(s) or 0) for s in STATS)
    for sk in chara.get("skill_array") or ():
        if isinstance(sk, dict) and sk.get("skill_id"):
            pts += skill_points(int(sk["skill_id"]), int(sk.get("level") or 1), chara, master)
    return round(pts)


def rank_of(score: int, master: Master) -> int:
    """The game's rank (1 = G ... see gm.finish.grade) for a rating, from single_mode_rank."""
    rank = 0
    for r, lo, _ in master.rank_bands:
        if score >= lo:
            rank = r
    return rank


# ---------------------------------------------------------------- live rating (panel, T78 screen)

# chara dict stat names (game) <- RunState stat names
_STATE_STAT = {"speed": "speed", "stamina": "stamina", "power": "power", "guts": "guts", "wiz": "wit"}


def chara_of(state, stats: dict | None = None, skills: dict | None = None) -> dict:
    """The `chara` dict `estimate` takes, from a RunState. `stats` (RunState names) and `skills`
    (id -> level) replace the state's own, for projections and what-ifs."""
    st = stats if stats is not None else state.stats
    out = {k: int(st.get(s) or 0) for k, s in _STATE_STAT.items()}
    for key, val in (state.aptitudes or {}).items():
        grp = "distance" if key in ("short", "mile", "middle", "long") else \
              "running_style" if key in ("nige", "senko", "sashi", "oikomi") else "ground"
        out[f"proper_{grp}_{key}"] = val
    lv = skills if skills is not None else held_skills(state)
    out["skill_array"] = [{"skill_id": s, "level": n} for s, n in lv.items()]
    return out


HALF_GAIN_AT = 1200       # stat gains past this count half


def gain_to(value: int, gain: int, cap: int) -> int:
    """`value` after a gain of `gain`: full up to 1200, half past it, never past `cap`."""
    full = max(0, min(gain, HALF_GAIN_AT - value))
    return min(value + full + (gain - full) // 2, max(cap, value))


def ending_stats(state) -> dict[str, int]:
    """The stats once the final phase's ending events are done (gm.races.ENDING_STATS_LEFT)."""
    g = getattr(state, "ending_stats_left", 0) or 0
    return {s: gain_to(int(v or 0), g, state.cap(s)) if g else int(v or 0) for s, v in state.stats.items()}


def held_skills(state) -> dict[int, int]:
    """skill id -> level of what the trainee holds now."""
    levels = getattr(state, "skill_levels", None) or {}
    return {int(s): int(levels.get(s, 1)) for s in state.learned_skills if s}


def replaced_by(sid: int, held, master: Master) -> list[int]:
    """The held skills a purchase of `sid` replaces: a ◎ replaces its ○, a gold its white
    (and a gold after ◎ the ◎). Lower tiers of the same group."""
    meta = master.skill_meta.get(sid)
    if meta is None or meta.group_rate <= 0:
        return []
    return [s for s in held if s != sid and (m := master.skill_meta.get(s)) is not None
            and m.group == meta.group and 0 < m.group_rate < meta.group_rate]


def with_purchase(held: dict[int, int], bought, master: Master) -> dict[int, int]:
    """The skills held after buying `bought` (ids), tier replacement applied."""
    out = dict(held)
    for sid in sorted(bought, key=lambda s: getattr(master.skill_meta.get(s), "group_rate", 0)):
        if (meta := master.skill_meta.get(sid)) and meta.group_rate < 0:
            out.pop(sid, None)
            continue
        for r in replaced_by(sid, out, master):
            out.pop(r, None)
        out[sid] = 1
    return out


def skills_total(held: dict[int, int], chara: dict, master: Master) -> float:
    return sum(skill_points(s, n, chara, master) for s, n in held.items())


def purchase_gain(bought, state, master: Master) -> float:
    """The rating `bought` (skill ids, lower tiers included) adds to the trainee's now."""
    held = held_skills(state)
    chara = chara_of(state)
    return skills_total(with_purchase(held, bought, master), chara, master) - skills_total(held, chara, master)


def option_values(opts, state, master: Master) -> dict[int, float]:
    """Per shop option, its rating step: its points minus the tier just below it in its group,
    whether held or bought with it. Summed along a group's tier chain they telescope to
    (top tier) - (held lower tier), which is what the purchase adds (gm.skills.plan)."""
    chara = chara_of(state)
    return option_steps(opts, state, master, lambda s, lv: skill_points(s, lv, chara, master))


def option_steps(opts, state, master: Master, value) -> dict[int, float]:
    """`option_values` for any per-skill value(skill id, level): only the top tier of a group
    counts (gm.activation: Team Trials activations too)."""
    held = held_skills(state)
    offered = {o.id for o in opts}
    out = {}
    for o in opts:
        meta = master.skill_meta.get(o.id)
        if meta is not None and meta.group_rate < 0:
            out[o.id] = -value(o.id, held[o.id]) if o.id in held else 0.0
            continue
        below = 0.0
        if meta is not None:
            lower = [s for s in master.skill_groups.get(meta.group, ())
                     if (s in held or s in offered) and 0 < master.skill_meta[s].group_rate < meta.group_rate]
            if lower:
                top = max(lower, key=lambda s: master.skill_meta[s].group_rate)
                below = value(top, held.get(top, 1))
        out[o.id] = value(o.id, 1) - below
    return out


def band(score: int, master: Master) -> dict:
    """Grade, its band and the distance to the next grade."""
    from .finish import grade
    r = rank_of(score, master)
    bands = {rk: (lo, hi) for rk, lo, hi in master.rank_bands}
    lo = bands.get(r, (0, 0))[0]
    nxt = next(((rk, b[0]) for rk, b in sorted(bands.items()) if b[0] > score), None)
    return {"score": int(score), "rank": r, "grade": grade(r) if r else "?", "lo": lo,
            "next_grade": grade(nxt[0]) if nxt else None, "next_at": nxt[1] if nxt else None,
            "to_next": nxt[1] - int(score) if nxt else None}


def breakdown(chara: dict, master: Master) -> dict | None:
    """`estimate`'s parts, plus the grade band; None without master.mdb's skill values."""
    if not master.skill_grade:
        return None
    stats = {s: round(stat_points(chara.get(s) or 0)) for s in STATS}
    skills, unique = 0.0, 0.0
    for sk in chara.get("skill_array") or ():
        if isinstance(sk, dict) and sk.get("skill_id"):
            sid = int(sk["skill_id"])
            pts = skill_points(sid, int(sk.get("level") or 1), chara, master)
            _, rarity = master.skill_group.get(sid, (0, 1))
            if rarity >= 3 and sid < 200000:
                unique += pts
            else:
                skills += pts
    total = round(sum(stats.values()) + skills + unique)
    return {**band(total, master), "parts": {"stats": sum(stats.values()), "skills": round(skills),
                                             "unique": round(unique)}, "stats": stats}


def stat_slope(value: int) -> float:
    """Rating per stat point at `value` (the slope of its 50-point block)."""
    b = max(int(value), 0) // BLOCK
    return SLOPES[min(b, len(SLOPES) - 1)]
