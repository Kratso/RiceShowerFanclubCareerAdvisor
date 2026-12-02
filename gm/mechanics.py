"""Grand Masters scenario mechanics: Insight Fragments, crystals, Divine Wisdom.

All rules here come from GameTora's Global scenario page
(https://gametora.com/umamusume/grand-masters). Anything that still needs to be
confirmed against captured packets is marked VERIFY.

Tree layout (left to right, slots 1..8 in-game, 0..7 here):

    fragments   f0 f1 | f2 f3 | f4 f5 | f6 f7
    crystals      c0  |   c1  |   c2  |   c3
    merged           m0       |      m1
    wisdom                    W

* Colour of any combined piece = colour of its LEFT child.
  -> m0 colour = f0 colour, m1 colour = f4 colour (in-game slots 1 and 5).
* Type of a combined piece = left child's type ~80%, right child's ~20%.
* Wisdom colour: if m0 and m1 share a colour -> guaranteed. Otherwise, of
  those two colours, the one with more of the 8 fragments wins (the third
  colour is ignored); a tie is a coin flip.
* Bonuses: each fragment +1 to its stat; each crystal / merged crystal
  +2 if its two children share a colour, +3 if they differ. All stack.
"""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from itertools import product
from typing import Iterable, Mapping, Sequence


class Color(str, Enum):
    BLUE = "blue"      # Godolphin Barb
    RED = "red"        # Darley Arabian
    YELLOW = "yellow"  # Byerley Turk


class FragType(str, Enum):
    SPD = "speed"
    STA = "stamina"
    POW = "power"
    GUTS = "guts"
    WIT = "wit"
    SP = "skill_pts"


GODDESS_NAME = {
    Color.BLUE: "Godolphin Barb",
    Color.RED: "Darley Arabian",
    Color.YELLOW: "Byerley Turk",
}

TREE_SIZE = 8
TYPE_LEFT_PROB = 0.8

# Permanent effects by Insight Level (index 0 = level 0).
TRAINING_BONUS_PCT = [0, 5, 8, 11, 13, 15]          # every goddess, stacks
BARB_HINT_RATE_PCT = [0, 20, 25, 30, 33, 35]
ARABIAN_ENERGY_DISCOUNT_PCT = [0, 10, 15, 18, 20, 23]
TURK_SUPPORT_EVENT_PCT = [0, 10, 15, 20, 23, 25]
TURK_CHAIN_EVENT_UP = [0, 20, 40, 60, 80, 90]
MAX_LEVEL = 5

STAT_CAPS = {"speed": 1500, "stamina": 1400, "power": 1500, "guts": 1300, "wit": 1300}

FACILITY_LEVEL_POINTS = [0, 12, 24, 36, 48]  # cumulative points for levels 2..5 (VERIFY cumulative vs per-level)


@dataclass(frozen=True)
class Fragment:
    color: Color
    type: FragType


@dataclass(frozen=True)
class Crystal:
    color: Color
    type: FragType
    bonus: int  # +2 same-colour children, +3 mixed


def crystal_bonus(left: Color, right: Color) -> int:
    return 2 if left == right else 3


def wisdom_color_from_full(frags: Sequence[Color]) -> dict[Color, float]:
    """Exact Wisdom colour distribution for a full tree of 8 fragment colours."""
    if len(frags) != TREE_SIZE:
        raise ValueError("need 8 fragments")
    a, b = frags[0], frags[4]
    if a == b:
        return {a: 1.0}
    na, nb = frags.count(a), frags.count(b)
    if na > nb:
        return {a: 1.0}
    if nb > na:
        return {b: 1.0}
    return {a: 0.5, b: 0.5}


def wisdom_color_probs(
    filled: Sequence[Color],
    future: Mapping[Color, float] | None = None,
) -> dict[Color, float]:
    """Wisdom colour distribution given the fragments already in the tree.

    `future` is the assumed colour distribution of each fragment still to come
    (defaults to uniform). Exact enumeration: at most 3^8 = 6561 cases.
    """
    future = _normalise(future or {c: 1.0 for c in Color})
    remaining = TREE_SIZE - len(filled)
    if remaining < 0:
        raise ValueError("tree overfull")
    out = {c: 0.0 for c in Color}
    colors = list(future)
    for tail in product(colors, repeat=remaining):
        p = 1.0
        for c in tail:
            p *= future[c]
        if p == 0:
            continue
        for c, q in wisdom_color_from_full(list(filled) + list(tail)).items():
            out[c] += p * q
    return out


def tree_flat_bonus(
    frags: Sequence[Fragment],
    crystals: Iterable[Crystal] = (),
) -> dict[FragType, int]:
    """Flat per-training bonus the current tree gives, by stat.

    Fragments are always +1 to their own type. Crystal types are random when
    formed, so pass the crystals as the game reports them (packet) when known.
    """
    out = {t: 0 for t in FragType}
    for f in frags:
        out[f.type] += 1
    for c in crystals:
        out[c.type] += c.bonus
    return out


def expected_crystal_bonus(left: Fragment, right: Fragment) -> dict[FragType, float]:
    """Expected stat bonus of the crystal that forms from two fragments."""
    b = crystal_bonus(left.color, right.color)
    out = {t: 0.0 for t in FragType}
    out[left.type] += TYPE_LEFT_PROB * b
    out[right.type] += (1 - TYPE_LEFT_PROB) * b
    return out


def completes_crystal(slot_index: int) -> bool:
    """True if a fragment placed at this 0-based slot forms a crystal (odd slot)."""
    return slot_index % 2 == 1


def colour_decides_slot(slot_index: int) -> bool:
    """Slots 0 and 4 (in-game 1 and 5) set the two merged-crystal colours."""
    return slot_index in (0, 4)


def fragments_awarded(tree_count: int, icon_count: int) -> int:
    """How many fragments an action really gives, given tree fullness.

    At 7 fragments a double cannot trigger; at 8 nothing is awarded.
    """
    if tree_count >= TREE_SIZE:
        return 0
    if tree_count == TREE_SIZE - 1:
        return min(icon_count, 1)
    return icon_count


def _normalise(d: Mapping[Color, float]) -> dict[Color, float]:
    s = sum(d.values())
    if s <= 0:
        raise ValueError("empty distribution")
    return {k: v / s for k, v in d.items()}
