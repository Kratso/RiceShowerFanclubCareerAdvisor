"""Run state model. Filled by gm.parse from packets, or by hand from JSON for testing."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

from .mechanics import Color, Crystal, Fragment, FragType

STATS = ("speed", "stamina", "power", "guts", "wit")


@dataclass
class SupportOnFacility:
    card_id: int
    bond: int = 0              # 0..100
    is_friend: bool = False    # friend/group cards don't count for Turk's forced friendship
    is_friendship: bool = False  # this card gives friendship training this turn
    has_hint: bool = False
    card_type: str = ""        # speed | stamina | power | guts | wit | friend | group
    is_ancestors: bool = False # Progenitors and Guides: 50% extra shard of a chosen colour


@dataclass
class FragmentIcon:
    color: Color
    type: FragType
    count: int = 1             # 2 when the icon shows x2


@dataclass
class Command:
    id: str                    # "speed", "stamina", ..., "rest", "outing", "infirmary", "race:<id>"
    kind: str                  # train | rest | outing | infirmary | race
    gains: dict[str, int] = field(default_factory=dict)  # stat -> predicted gain (from server)
    sp: int = 0
    energy: int = 0            # signed energy change
    fail_rate: float = 0.0     # 0..1
    supports: list[SupportOnFacility] = field(default_factory=list)
    fragment: Optional[FragmentIcon] = None
    enabled: bool = True
    objective: bool = False    # career objective race (always 2 shards)
    note: str = ""             # e.g. race name
    level: int = 0             # facility level 1..5 (trainings; 0 = unknown)


@dataclass
class RunState:
    turn: int
    stats: dict[str, int]
    energy: int
    max_energy: int = 100
    mood: int = 3              # 1 awful .. 5 great (VERIFY packet scale)
    skill_pts: int = 0
    fans: int = 0
    tree: list[Fragment] = field(default_factory=list)
    crystals: list[Crystal] = field(default_factory=list)
    goddess_levels: dict[Color, int] = field(default_factory=lambda: {c: 0 for c in Color})
    wisdom_ready: bool = False
    commands: list[Command] = field(default_factory=list)
    scenario_id: Optional[int] = None
    objective_race_next_turn: bool = False
    bursts_done: Optional[int] = None   # total Wisdoms absorbed; defaults to sum of levels
    sp_bonus_on_board: int = 0          # flat SP bonus currently given by the tree
    wisdom_color: Optional[Color] = None  # colour of the formed Wisdom (node 15) when the packet says
    absorbed_this_turn: bool = False    # a Wisdom was absorbed this turn (tree spent, no drops until next turn)

    @property
    def total_bursts(self) -> int:
        return self.bursts_done if self.bursts_done is not None else sum(self.goddess_levels.values())

    @property
    def tree_colors(self) -> list[Color]:
        return [f.color for f in self.tree]

    @property
    def next_slot(self) -> int:
        return len(self.tree)
