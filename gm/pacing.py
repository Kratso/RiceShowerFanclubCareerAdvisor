"""Pacing: how fast the tree must fill, and which tree is the Red anchor tree.

From Victoria Frontier's min-max guide (transcripts in the plan doc, section 3.3):
* ~12 bursts: Junior 3 (+4 shards, ideally 4), Classic 4, Senior 4, finals Red.
* Classic/Senior: Early Jul = latest 2nd burst, Late Sep = latest 3rd, Early Oct =
  set slot 1 Red, Late Dec = pop Red. Finals: set Red on 73, pop on the GM race (78).
* Slack = collection turns left - ceil((8 - filled) / 2). Zero slack -> take doubles
  and lock the anchor; positive slack -> a strong click, recovery or a 1-turn hold is OK.

Deadlines are POP turns. A Wisdom is absorbed at the start of a turn, so the tree must be
full by the end of the turn before: popping on A means the tree is full by A-1, and the
pop turn's own action (a race only when forced or chosen) never counts as a
collection turn. Collection turns for a pop on A, from the current turn t: t .. A-1
(A - t turns). After a pop on P the fresh tree collects from P+1 (the parser sees no
drops on the absorb turn).
"""
from __future__ import annotations

import math
from dataclasses import dataclass

from . import calendar as cal
from .mechanics import TREE_SIZE, Color

BURST_TARGETS = {1: 3.5, 2: 4, 3: 4}   # Junior target = 3 bursts + 4 shards
# Approximate bursts already done when a year starts (used to tell which of the
# year's bursts the current tree is). Real counts come from packets when known.
YEAR_START_BURSTS = {1: 0, 2: 3, 3: 7}


@dataclass
class Pace:
    deadline: int | None          # turn by which the current tree should be popped
    deadline_reason: str
    red_tree: bool                # the current tree is the one popped at a Red anchor
    slack: int | None             # spare turns before the deadline (None = no deadline)
    min_doubles: int | None       # doubles still required to make the deadline (None if impossible)
    bursts_vs_target: str
    burst_deficit: float = 0.0    # expected - have (positive = behind pace)
    extra_needed: int = 0         # fragments beyond ordinary doubles


def rae_enabled(cfg: dict) -> bool:
    return cfg.get("advisor") == "experimental" and (cfg.get("pacing") or {}).get("rae", False)


def guides_capacity(state, anchor: int) -> int:
    """Possible extras, not expected drops. Today's command and forced races constrain them."""
    if state.turn >= anchor or state.absorbed_this_turn:
        return 0
    has_card = state.goddess_outings_done is not None or any(
        s.is_ancestors for c in state.commands for s in c.supports)
    if not has_card:
        return 0
    today = any(c.enabled and c.kind == "train" and c.fragment and c.fragment.count == 2
                and c.fail_rate < 1 and any(s.is_ancestors for s in c.supports) for c in state.commands)
    return int(today) + sum(t not in state.objective_turns for t in range(state.turn + 1, anchor))


def min_collect_turns(filled: int) -> int:
    return math.ceil(max(TREE_SIZE - filled, 0) / 2)


def full_by(pop_turn: int) -> int:
    """Last turn whose action can still add to a tree popped on `pop_turn`."""
    return pop_turn - 1


def fresh_tree_can_fill(turn: int, pop_turn: int) -> bool:
    """Can a tree emptied on `turn` (collecting from turn+1) be full by pop_turn - 1,
    with doubles every turn?"""
    return 2 * max(pop_turn - turn - 1, 0) >= TREE_SIZE


def required_doubles(turns_left_incl_pop: int, filled: int) -> int | None:
    """Doubles needed to fill the tree by the pop turn (pop turn collects nothing).

    None = impossible with ordinary 1-2 shard actions.
    """
    opportunities = turns_left_incl_pop - 1
    needed = TREE_SIZE - filled
    if needed > 2 * opportunities:
        return None
    return max(0, needed - opportunities)


def latest_pop_before(anchor: int, buffer: int = 1) -> int:
    """Latest turn to pop the previous tree so a fresh Red tree can still fill
    with doubles (4 collection turns) plus `buffer` spare turns before `anchor`."""
    return anchor - min_collect_turns(0) - buffer - 1


def next_red_anchor(turn: int, include_junior: bool) -> int | None:
    anchors = ((cal.JUNIOR_RED_ANCHOR,) if include_junior else ()) + cal.RED_ANCHORS
    for a in anchors:
        if a >= turn:
            return a
    return None


def reachable_anchor(turn: int, filled: int, wisdom_ready: bool, include_junior: bool,
                     extra_capacity: int = 0) -> tuple[int | None, str]:
    """Next Red anchor this tree (or a later one) can still be popped on.

    A tree that can't fill before the anchor's turn, even with doubles every turn, has
    missed it: chasing Red for it only burns pace (the run's turn-45 tree could take at
    most 6 shards before 48, popped Red on 49 and the next real anchor was 72).
    """
    anchor = next_red_anchor(turn, include_junior)
    note = ""
    while anchor is not None and not wisdom_ready and required_doubles(anchor - turn + 1, filled) is None:
        if TREE_SIZE - filled <= 2 * (anchor - turn) + extra_capacity:
            break
        extra_capacity = 0
        note = f"turn {anchor} out of reach for this tree; "
        anchor = next_red_anchor(anchor + 1, include_junior)
    return anchor, note


def pace(turn: int, filled: int, wisdom_ready: bool, total_levels: int,
         include_junior_red: bool = False, buffer: int = 1, *, rae: bool = False,
         year_start: int | None = None, extra_capacity: int = 0) -> Pace:
    if rae:
        include_junior_red = total_levels >= 3 or turn == cal.GROWTH_RACE_TURN
    anchor, missed = reachable_anchor(turn, filled, wisdom_ready, include_junior_red, extra_capacity)
    red_tree = False
    deadline, reason = None, "no deadline"
    if anchor is not None:
        latest_prev = latest_pop_before(anchor, buffer)
        est_fill = turn + min_collect_turns(filled)
        if wisdom_ready:
            # A full tree: it is the Red tree only if we're already past the latest pop.
            red_tree = turn > latest_prev
            deadline = anchor if red_tree else latest_prev
        elif est_fill > latest_prev:
            red_tree = True
            deadline = anchor
        else:
            deadline = latest_prev
        reason = missed + (
            f"Red anchor turn {anchor} ({cal.label(anchor)}): tree full by turn {full_by(anchor)}, pop on {anchor}"
            if red_tree else
            f"tree full by turn {full_by(deadline)}, pop by {deadline}, to leave room for the Red tree "
            f"(full by {full_by(anchor)}, pop on {anchor})")
        y = cal.year(turn)
        if not red_tree and y in (2, 3):
            ya = cal.year_anchors(y)
            done_this_year = total_levels - (year_start if year_start is not None else YEAR_START_BURSTS[y])
            for key, nth, label in (("latest_second", 2, "latest 2nd burst (Early Jul)"),
                                    ("latest_third", 3, "latest 3rd burst (Late Sep)")):
                if done_this_year >= nth:
                    continue          # this year's nth burst is already done
                if turn <= ya[key] < deadline:
                    deadline, reason = ya[key], f"{label}: tree full by turn {full_by(ya[key])}, pop by {ya[key]}"
                    break

    if rae and turn <= cal.GROWTH_RACE_TURN and total_levels < 3:
        red_tree = False
        deadline = latest_pop_before(cal.GROWTH_RACE_TURN, buffer)
        reason = "Aim for three uses by late September. Keep collecting if behind."
    slack = min_doubles = None
    extra_needed = 0
    if deadline is not None:
        if wisdom_ready:
            slack = deadline - turn
            min_doubles = 0
        else:
            collect_left = deadline - turn          # turns before the pop turn
            slack = collect_left - min_collect_turns(filled)
            min_doubles = required_doubles(deadline - turn + 1, filled)
            if red_tree and min_doubles is None and extra_capacity:
                extra_needed = TREE_SIZE - filled - 2 * collect_left
                reason += f". Needs {extra_needed} extra fragment(s) from Guides beyond doubles."

    y = min(cal.year(turn), 3)
    done_target = sum(BURST_TARGETS[k] for k in range(1, y))
    year_frac = ((turn - 1) % cal.TURNS_PER_YEAR + 1) / cal.TURNS_PER_YEAR
    expected = done_target + BURST_TARGETS[y] * year_frac
    if rae:
        expected = turn / 6  # 4, 8, 12 and 13 at T24, T48, T72 and T78
    have = total_levels + filled / TREE_SIZE
    return Pace(deadline, reason, red_tree, slack, min_doubles,
                f"{have:.1f} bursts vs ~{expected:.1f} on pace", round(expected - have, 2), extra_needed)


def pressure(p: Pace) -> float:
    """Multiplier on fragment progress value: 1.0 relaxed, up to ~2.5 at zero slack."""
    behind = 1.0 + min(max(p.burst_deficit, 0.0), 1.5) * 0.4   # up to 1.6 when far behind
    if p.slack is None:
        return behind
    if p.min_doubles is None or p.slack < 0:
        return 2.5
    return max({0: 2.2, 1: 1.6, 2: 1.2}.get(p.slack, 1.0), behind)


def red_target(p: Pace) -> Color | None:
    return Color.RED if p.red_tree else None
