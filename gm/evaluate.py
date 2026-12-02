"""Scorer: ranks every available action and explains why.

Score units are "weighted stat points". Every coefficient lives in config.yaml.
A transparent linear model so each term can be seen and tuned; Phase 4 replaces
the fragment/absorb parts with a simulator lookahead.

v2 (after the VF / NexusPace transcripts): pacing-aware fragment value, Red
anchor trees, Blue SP-per-head and Yellow new-rainbow absorb rules, Ancestors
colour pick, and "don't carry a full tree into an objective race".
"""
from __future__ import annotations

from dataclasses import dataclass, field

from . import calendar as cal
from . import pacing
from .mechanics import (
    STAT_CAPS, TREE_SIZE, Color, Fragment, FragType,
    colour_decides_slot, completes_crystal, expected_crystal_bonus,
    fragments_awarded, wisdom_color_from_full, wisdom_color_probs,
)
from .plan import load_plan, status_lines
from .state import Command, RunState, SupportOnFacility

TYPE_TO_STAT = {
    FragType.SPD: "speed", FragType.STA: "stamina", FragType.POW: "power",
    FragType.GUTS: "guts", FragType.WIT: "wit",
}
NON_RAINBOW_TYPES = {"friend", "group"}


@dataclass
class Recommendation:
    command: Command
    score: float
    breakdown: dict[str, float] = field(default_factory=dict)
    reasons: list[str] = field(default_factory=list)


@dataclass
class Advice:
    turn_label: str
    ranked: list[Recommendation]
    absorb: str | None
    plan_status: list[str]
    target_color: Color | None
    target_reason: str
    wisdom_probs: dict[Color, float]
    pace: pacing.Pace
    ancestors_pick: str | None = None


# ---------------------------------------------------------------- helpers

def stat_weight(stat: str, state: RunState, cfg: dict) -> float:
    w = cfg["weights"]
    cur = state.stats.get(stat, 0)
    if cur >= STAT_CAPS[stat]:
        return 0.0
    target = cfg["builds"][cfg["build"]][stat]
    base = w["stat"][stat]
    return base if cur < target else base * w["over_target"]


def energy_price(state: RunState, cfg: dict) -> float:
    w = cfg["weights"]
    p = w["energy"]
    if state.energy < w["energy_low"]:
        p *= w["energy_low_mult"]
    tus = cal.turns_until_summer(state.turn)
    if tus is not None and 0 < tus <= 4:
        p *= w["energy_pre_summer_mult"]
    return p


def stat_share(stat: str, state: RunState) -> float:
    """Rough chance that a turn's training yields this stat (so a flat +1 applies)."""
    trains = [c for c in state.commands if c.kind == "train" and c.enabled]
    if not trains:
        return 0.4
    return sum(1 for c in trains if c.gains.get(stat, 0) > 0) / len(trains)


def type_unit_value(t: FragType, state: RunState, cfg: dict) -> float:
    """Value of +1 flat bonus of this type for one turn."""
    if t == FragType.SP:
        return cfg["weights"]["skill_pts"]
    stat = TYPE_TO_STAT[t]
    return stat_share(stat, state) * stat_weight(stat, state, cfg)


def future_mix(cfg: dict) -> dict[Color, float]:
    return {Color(k): v for k, v in cfg["fragments"]["future_mix"].items()}


def new_rainbows(supports: list[SupportOnFacility]) -> int:
    """Cards a Yellow burst would newly turn into friendship training."""
    return sum(1 for s in supports if not s.is_friendship and s.card_type not in NON_RAINBOW_TYPES)


def blue_sp(supports: list[SupportOnFacility], board_sp_bonus: int) -> int:
    """VF: 20 SP per head, 25 for Wit cards, plus the board's SP-shard bonus once."""
    if not supports:
        return 0
    return sum(25 if s.card_type == "wit" else 20 for s in supports) + board_sp_bonus


# ---------------------------------------------------------------- colour target

def choose_target(state: RunState, cfg: dict, p: pacing.Pace) -> tuple[Color | None, str]:
    if p.red_tree:
        return Color.RED, p.deadline_reason
    # Outside anchor trees: earliest unmet milestone. A Red milestone due on an
    # anchor turn counts the anchor pop itself (+1), so it only asks for the rest.
    def still_needed(m):
        have = state.goddess_levels.get(m.color, 0)
        if m.color == Color.RED and m.by_turn in cal.RED_ANCHORS and state.turn <= m.by_turn:
            have += 1
        return have < m.level
    todo = [m for m in load_plan(cfg) if still_needed(m)]
    if todo:
        m = todo[0]
        return m.color, f"plan: {m.color.value} {m.level} by turn {m.by_turn}"
    pref = cfg.get("colour_preference", ["blue", "yellow", "red"])
    return Color(pref[0]), "default preference (Blue > Yellow outside Red anchors)"


# ---------------------------------------------------------------- fragments

def fragment_value(cmd: Command, state: RunState, cfg: dict, target: Color | None,
                   press: float) -> tuple[float, list[str]]:
    if not cmd.fragment or state.wisdom_ready:
        return 0.0, []
    fc = cfg["fragments"]
    count = 2 if cmd.objective else cmd.fragment.count
    n = fragments_awarded(len(state.tree), count)
    if n == 0:
        return 0.0, []
    tree = list(state.tree)
    colors_before = [f.color for f in tree]
    total, reasons = 0.0, []
    for _ in range(n):
        slot = len(tree)
        new = Fragment(cmd.fragment.color, cmd.fragment.type)
        turns_in_tree = (TREE_SIZE - slot) / fc["avg_per_turn"]
        v = turns_in_tree * type_unit_value(new.type, state, cfg)
        if completes_crystal(slot):
            for t, b in expected_crystal_bonus(tree[slot - 1], new).items():
                v += b * max(turns_in_tree - 0.5, 0) * type_unit_value(t, state, cfg)
            if tree[slot - 1].color != new.color:
                reasons.append("mixed-colour crystal (+3)")
        v += press * fc["wisdom_value"] / TREE_SIZE
        if colour_decides_slot(slot):
            reasons.append(f"fills slot {slot + 1} (colour anchor)")
        tree.append(new)
        total += v
    if target is not None:
        mix = future_mix(cfg)
        p0 = wisdom_color_probs(colors_before, mix).get(target, 0.0)
        p1 = wisdom_color_probs([f.color for f in tree], mix).get(target, 0.0)
        premium = fc["colour_premium"] * (fc["red_anchor_mult"] if target == Color.RED else 1.0)
        total += (p1 - p0) * premium
        if abs(p1 - p0) >= 0.1:
            reasons.append(f"P({target.value}) {p0:.0%}→{p1:.0%}")
    if n == 2:
        reasons.append("x2 shards")
    return total, reasons


def ancestors_pick(state: RunState, slot: int, target: Color | None) -> tuple[Color | None, str]:
    """Which colour to choose in Ancestors' 'Change of Pace' event, for a shard landing at `slot`."""
    if slot >= TREE_SIZE:
        return None, "tree full"
    if target is None:
        target = Color.BLUE
    if colour_decides_slot(slot):
        return target, f"slot {slot + 1} is a colour anchor"
    tree = state.tree
    anchors_locked = len(tree) > 4 and tree[0].color == tree[4].color
    if anchors_locked and completes_crystal(slot) and slot - 1 < len(tree):
        left = tree[slot - 1].color
        other = next(c for c in (Color.BLUE, Color.YELLOW, Color.RED) if c != left)
        return other, "anchors locked; differ from left shard for a +3 crystal"
    return target, "adds to the target colour's majority"


# ---------------------------------------------------------------- per command

def score_command(cmd: Command, state: RunState, cfg: dict, target: Color | None,
                  press: float) -> Recommendation:
    w = cfg["weights"]
    bd: dict[str, float] = {}
    reasons: list[str] = []

    ok = 1.0 - cmd.fail_rate
    bd["stats"] = ok * sum(g * stat_weight(s, state, cfg) for s, g in cmd.gains.items() if s in STAT_CAPS)
    bd["skill_pts"] = ok * cmd.sp * w["skill_pts"]
    hints = sum(1 for s in cmd.supports if s.has_hint)
    bd["hints"] = ok * hints * w["hint"]

    decay = max(0.0, 1.0 - state.turn / w["bond_decay_turn"])
    bonding = [s for s in cmd.supports if s.bond < 80 and not s.is_friendship]
    bd["bond"] = sum(w["bond_per_card"] * (w["ancestors_bond_mult"] if s.is_ancestors else 1.0)
                     for s in bonding) * decay
    friends = sum(1 for s in cmd.supports if s.is_friendship)
    if friends:
        reasons.append(f"{friends} rainbow")

    price = energy_price(state, cfg)
    if cmd.energy < 0:
        bd["energy"] = cmd.energy * price
    elif cmd.energy > 0:
        usable = min(cmd.energy, state.max_energy - state.energy)
        bd["energy"] = usable * price
        if usable < cmd.energy * 0.5:
            reasons.append("energy would overflow")

    if cmd.fail_rate > 0:
        bd["fail_risk"] = -cmd.fail_rate * w["fail_mood_penalty"]
        if cmd.fail_rate >= 0.1:
            reasons.append(f"{cmd.fail_rate:.0%} fail")

    if cmd.kind == "race":
        bd["race"] = w["race_base"]

    fv, fr = fragment_value(cmd, state, cfg, target, press)
    bd["fragments"] = fv
    reasons += fr

    anc = next((s for s in cmd.supports if s.is_ancestors), None)
    if anc and cmd.kind == "train" and not state.wisdom_ready:
        awarded = fragments_awarded(len(state.tree), cmd.fragment.count if cmd.fragment else 0)
        slot = len(state.tree) + awarded
        if slot < TREE_SIZE:
            bd["ancestors"] = ok * 0.5 * (press * cfg["fragments"]["wisdom_value"] / TREE_SIZE
                                          + cfg["fragments"]["colour_premium"] * 0.15)
            c, _ = ancestors_pick(state, slot, target)
            reasons.append(f"Ancestors 50%: pick {c.value}")

    return Recommendation(cmd, round(sum(bd.values()), 1), {k: round(v, 1) for k, v in bd.items()}, reasons)


# ---------------------------------------------------------------- absorb

def absorb_advice(state: RunState, cfg: dict, p: pacing.Pace) -> str | None:
    if not state.wisdom_ready or len(state.tree) < TREE_SIZE:
        return None
    a = cfg["absorb"]
    probs = wisdom_color_from_full(state.tree_colors)
    color = max(probs, key=probs.get)
    trains = [c for c in state.commands if c.kind == "train" and c.enabled]
    anchors = cal.RED_ANCHORS + ((cal.JUNIOR_RED_ANCHOR,) if cfg["pacing"]["junior_red"] else ())
    tight = p.slack is not None and p.slack <= 0

    if color == Color.RED:
        if state.turn in anchors:
            return "Absorb RED now, before the scenario race (+35% race rewards, +50 energy)."
        if p.red_tree and p.deadline and p.deadline - state.turn <= a["red_hold_max"]:
            return (f"Hold RED for turn {p.deadline} ({cal.label(p.deadline)}): "
                    f"{p.deadline - state.turn} turn(s) without shards is the price of the +35% race bonus.")
        if state.objective_race_next_turn:
            return "Absorb RED now: tomorrow's objective race would give 2 shards the full tree can't take."
        if state.energy < a["red_energy_below"] or tight:
            return "Absorb RED now (+50 energy, max mood, facilities past Lv5)."
        return (f"RED ready at {state.energy} energy. Pop it when energy drops below {a['red_energy_below']} "
                f"or within {max(p.slack or 0, 0)} turn(s) to stay on pace.")

    if state.objective_race_next_turn:
        return f"Absorb {color.value.upper()} now: an objective race next turn would waste 2 shards (and it does nothing on a race turn)."

    if color == Color.BLUE:
        best = max(trains, key=lambda c: blue_sp(c.supports, state.sp_bonus_on_board), default=None)
        heads = len(best.supports) if best else 0
        sp = blue_sp(best.supports, state.sp_bonus_on_board) if best else 0
        if heads >= a["blue_min_cards"] or tight:
            return f"Absorb BLUE now and train {best.id}: {heads} heads ≈ +{sp} SP plus hints."
        return f"BLUE ready; best is {best.id if best else '-'} with {heads} heads (≈{sp} SP). Wait ≤{min(p.slack or 0, a['max_wait_turns'])} turn(s) for 3+."

    if color == Color.YELLOW:
        def key(c):
            return (new_rainbows(c.supports), c.id not in ("speed", "wit"))
        best = max(trains, key=key, default=None)
        n = new_rainbows(best.supports) if best else 0
        if n >= a["yellow_min_new_rainbows"]:
            return f"Absorb YELLOW now and train {best.id}: {n} new rainbows."
        if tight:
            return f"Absorb YELLOW now for pacing ({n} new rainbows on {best.id if best else '-'}; low value)."
        return f"YELLOW ready: only {n} new rainbows available (2 = neutral). Wait ≤{min(p.slack or 0, a['max_wait_turns'])} turn(s) for 3+ on a non-Speed/Wit facility."
    return None


# ---------------------------------------------------------------- entry point

def advise(state: RunState, cfg: dict) -> Advice:
    p = pacing.pace(state.turn, len(state.tree), state.wisdom_ready, state.total_bursts,
                    include_junior_red=cfg["pacing"]["junior_red"], buffer=cfg["pacing"]["buffer"])
    press = pacing.pressure(p)
    target, why = choose_target(state, cfg, p)
    probs = wisdom_color_probs(state.tree_colors, future_mix(cfg))
    ranked = sorted(
        (score_command(c, state, cfg, target, press) for c in state.commands if c.enabled),
        key=lambda r: r.score, reverse=True,
    )
    pick = None
    if not state.wisdom_ready:
        c, r = ancestors_pick(state, len(state.tree), target)
        if c:
            pick = f"If Ancestors' event fires: pick {c.value.upper()} ({r})"
    return Advice(
        turn_label=cal.label(state.turn),
        ranked=ranked,
        absorb=absorb_advice(state, cfg, p),
        plan_status=status_lines(load_plan(cfg), state.goddess_levels, state.turn),
        target_color=target,
        target_reason=why,
        wisdom_probs=probs,
        pace=p,
        ancestors_pick=pick,
    )
