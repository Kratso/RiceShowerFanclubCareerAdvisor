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
