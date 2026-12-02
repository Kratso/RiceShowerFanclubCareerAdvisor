"""Turn calendar. Assumes 24 turns per year, turn 1 = Junior Early January
(the convention UmaLauncher logs use). VERIFY against the `turn` field in packets.
"""
from __future__ import annotations

TURNS_PER_YEAR = 24
MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
YEAR_NAMES = ["Junior", "Classic", "Senior"]

# Year-end special races (late December) and the final.
GROWTH_RACE_TURN = 24
WBC_TURN = 48
SWBC_TURN = 72
# Five training turns follow the SWBC (73-77), then the GM race is its own turn (78).
# VF: set a Red tree on 73 and pop it on the GM race turn itself.
GM_TURN = SWBC_TURN + 6          # VERIFY against packet turn numbers
LAST_TURN = GM_TURN

# Turns where a Red burst should be popped (+35% race bonus on the scenario race).
RED_ANCHORS = (WBC_TURN, SWBC_TURN, GM_TURN)
JUNIOR_RED_ANCHOR = GROWTH_RACE_TURN   # optional; don't sacrifice pace for it


def year_anchors(y: int) -> dict[str, int]:
    """VF's backward schedule for Classic (2) and Senior (3).

    latest_second = Early Jul, latest_third = Late Sep,
    red_set = Early Oct (start the Red tree, slot 1), red_pop = Late Dec.
    """
    base = (y - 1) * TURNS_PER_YEAR
    return {"latest_second": base + 13, "latest_third": base + 18,
            "red_set": base + 19, "red_pop": base + 24}

SUMMER_TURNS = set(range(37, 41)) | set(range(61, 65))   # Classic + Senior Jul–Aug


DEBUT_TURN = 12      # Junior Make Debut when the route doesn't say (both Taiki runs: turn 12)


def race_available(turn: int, debut_turn: int | None = None) -> bool:
    """Can a race be run on this turn at all? No races before the debut, none on the
    finals training turns 73-77; after Senior Late Dec the only race is the GM final (78).
    The year-end races on 24/48/72 run by themselves at the end of the turn; the turn is
    race-only when it is also a route objective (run 3: 48 and 72). The parser follows
    the packet's command list; this is for assumptions about future turns."""
    debut = DEBUT_TURN if debut_turn is None else debut_turn
    if turn < debut or turn > LAST_TURN:
        return False
    return turn <= SWBC_TURN or turn == GM_TURN


def year(turn: int) -> int:
    """1 = Junior, 2 = Classic, 3 = Senior (4 = post-SWBC finals stretch)."""
    return min((turn - 1) // TURNS_PER_YEAR + 1, 4)


def label(turn: int) -> str:
    if turn > SWBC_TURN:
        return f"Finals stretch (turn {turn})"
    y = year(turn)
    idx = (turn - 1) % TURNS_PER_YEAR
    half = "Early" if idx % 2 == 0 else "Late"
    return f"{YEAR_NAMES[y - 1]} {half} {MONTHS[idx // 2]}"


def is_summer(turn: int) -> bool:
    return turn in SUMMER_TURNS


def turns_until_summer(turn: int) -> int | None:
    future = [t for t in sorted(SUMMER_TURNS) if t >= turn]
    return (future[0] - turn) if future else None


def next_year_end_race(turn: int) -> int | None:
    for t in (GROWTH_RACE_TURN, WBC_TURN, SWBC_TURN):
        if t >= turn:
            return t
    return None


def training_turns_left(turn: int) -> int:
    """Rough count of remaining turns that can be spent training."""
    return max(LAST_TURN - turn, 0)
