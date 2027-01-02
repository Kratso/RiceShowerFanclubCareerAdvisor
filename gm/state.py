"""Run state model. Filled by gm.parse from packets, or by hand from JSON for testing."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

from .mechanics import STAT_CAPS, Color, Crystal, Fragment, FragType

STATS = ("speed", "stamina", "power", "guts", "wit")
# Aptitude keys (packet `proper_*`), 1 = G ... 8 = S.
DISTANCES = ("short", "mile", "middle", "long")
STYLES = ("nige", "senko", "sashi", "oikomi")
GROUNDS = ("turf", "dirt")
APTITUDE_KEYS = DISTANCES + STYLES + GROUNDS
APTITUDE_LETTERS = {1: "G", 2: "F", 3: "E", 4: "D", 5: "C", 6: "B", 7: "A", 8: "S"}


@dataclass
class SupportOnFacility:
    card_id: int
    bond: int = 0              # 0..100
    is_friend: bool = False    # friend/group cards don't count for Turk's forced friendship
    is_friendship: bool = False  # this card gives friendship training this turn
    has_hint: bool = False
    card_type: str = ""        # speed | stamina | power | guts | wit | friend | group
    is_ancestors: bool = False # Progenitors and Guides: 50% extra shard of a chosen colour
    hint_skills: tuple = ()    # master.SkillTags of the skills this card can hint (empty = unknown)
    hint_pool: tuple = ()      # (skill id, SkillTags) per skill this card can hint (master.mdb; empty = unknown)
    hint_levels: int = 1       # hint levels one hint gives: 1 + the card's Hint Lv Up
    hint_stats: dict = field(default_factory=dict)   # the card's stat hint instead of a skill: {stat|"sp": n}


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
class EventEffect:
    """One line of an event choice's outcome (decoded `gain_param_array` entry, gm.events)."""
    kind: str                  # stat | sp | energy | max_energy | mood | bond | hint | status | shard | drop | other
    target: str = ""           # stat name, skill id, chara/card id, condition id, colour value
    amount: int = 0            # signed
    raw: tuple = ()            # (display_id, effect_value_0, effect_value_1, effect_value_2)


@dataclass
class EventChoice:
    number: int                # visible position (1 = top option), after mapping any reward IDs
    outcomes: list[list[EventEffect]] = field(default_factory=list)   # possible outcomes; [] = unknown
    source: str = ""           # preview (server, this event) | table (data/events.sqlite) | "" (no data)


@dataclass
class PendingEvent:
    """A training event waiting for a choice (`unchecked_event_array[0]`, Milestone 5)."""
    event_id: int
    story_id: int
    n_choices: int
    chara_id: int = 0
    support_card_id: int = 0
    name: str = ""
    choices: list[EventChoice] = field(default_factory=list)
    reward_indices: tuple[int, ...] = ()  # gain_select_id_index in screen order

    @property
    def is_choice(self) -> bool:
        return self.n_choices >= 2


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
    velocity_skills: Optional[int] = None   # learned target-speed skills, when Ramonu Wit is in the deck
    speed_skill_hints: dict = field(default_factory=dict)   # unlearned target-speed skill id -> hint level (Ramonu decks)
    skill_hints: dict = field(default_factory=dict)   # skill id -> hint level now (0..5), for the deck's hint skills
    learned_skills: frozenset = frozenset()            # skill ids already learned
    skill_levels: dict = field(default_factory=dict)   # learned skill id -> level (the unique skill's level counts for the rating)
    skill_tips: dict = field(default_factory=dict)     # (group_id, rarity) -> hint level, every hint (skill_tips_array)
    talent_level: int = 0                              # trainee's talent rank (evolutions, card skill set)
    skill_upgrades: tuple = ()                         # (condition id, current, total) per evolution condition
    race_turns: list[int] = field(default_factory=list)   # turns raced so far this run (gm.races.RaceLog)
    race_results: list = field(default_factory=list)      # (turn, program id, finish) per race run (race_history)
    races_on_offer: frozenset = frozenset()               # optional races on offer this turn (race_condition_array)
    conditions: frozenset = frozenset()                   # condition ids on the trainee (chara_effect_id_array)
    run_goals: list = field(default_factory=list)         # fan / race-result objectives (master.run_goals)
    deck_cards: dict = field(default_factory=dict)     # support card id -> bond, the deck (incl. the borrowed card)
    chains: list[dict] = field(default_factory=list)  # deck support chain snapshots
    inspirations: dict = field(default_factory=dict)  # turn -> position/factor pairs, None while rolling
    inspiration_active: bool = False
    deck_charas: Optional[dict] = None                 # chara id -> bond for the deck's cards; None = unknown (no master.mdb)
    race_bonus: Optional[int] = None   # deck total Race Bonus % (master.mdb; None = unknown)
    fan_bonus: Optional[int] = None    # deck total Fan Bonus % (master.mdb; None = unknown)
    goddess_levels: dict[Color, int] = field(default_factory=lambda: {c: 0 for c in Color})
    wisdom_ready: bool = False
    commands: list[Command] = field(default_factory=list)
    scenario_id: Optional[int] = None
    objective_race_next_turn: bool = False
    bursts_done: Optional[int] = None   # total Wisdoms absorbed; defaults to sum of levels
    sp_bonus_on_board: int = 0          # flat SP bonus currently given by the tree
    wisdom_color: Optional[Color] = None  # colour of the formed Wisdom (node 15) when the packet says
    absorbed_this_turn: bool = False    # a Wisdom was absorbed this turn (tree spent, no drops until next turn)
    goddess_outings_done: Optional[int] = None   # Progenitors goddess outings done (of 5); None = unknown
    goddess_outing_pick: Optional[Color] = None  # goddess to pick on the next one (each once, then Darley/Red x2)
    goddess_dates_done: Optional[frozenset] = None  # gm.dates keys done (darley, godolphin, byerley, students, you)
    goddess_outing_open: bool = True             # the goddess outing is unlocked (parser drops it when not)
    # Milestone 4: per-run targets.
    stat_caps: dict[str, int] = field(default_factory=dict)   # chara_info.max_*; empty = mechanics.STAT_CAPS
    aptitudes: dict[str, int] = field(default_factory=dict)   # APTITUDE_KEYS -> 1 (G) .. 8 (S)
    card_id: int = 0                    # trainee card (chara_info.card_id); chara id = card_id // 100
    chara_name: str = ""                # from master.mdb when available
    run_id: str = ""                    # chara_info.single_mode_chara_id (one per career); "" = hand-made state
    start_time: str = ""                # chara_info.start_time
    objective_distances: list[int] = field(default_factory=list)  # metres of the route's objective races
    objective_places: dict = field(default_factory=dict)          # objective race turn -> (program, finish it needs; 0 = run it)
    race_result: Optional[object] = None                           # gm.racelist.RaceResult on a race's result screen
    continues_left: Optional[int] = None                          # home_info.available_continue_num (alarm clocks)
    objective_turns: list[int] = field(default_factory=list)      # turns of the route's objective races (master.mdb)
    objective_programs: dict = field(default_factory=dict)        # objective turn -> program id (master.mdb)
    final_phase: bool = False           # the GM race (turn 78) is run: ending events, last skill buys, then the finish
    ending_sp_left: int = 0             # SP the ending events still give (gm.races.ENDING_SP_LEFT), in the final phase
    ending_stats_left: int = 0          # what they still add to each stat (gm.races.ENDING_STATS_LEFT; half past 1200)
    event: Optional[PendingEvent] = None   # Milestone 5: event on screen (first of unchecked_event_array)
    stat_model: object = field(default=None, repr=False, compare=False)  # set by evaluate.advise (gm.targets.StatModel)
    successful_training: str | None = None  # facility confirmed by this response's command_result
    failed_training: str | None = None
    event_training: str | None = None  # last facility for chained event rewards, separate from UI result signals
    activated_wisdom: Color | None = None  # active effect, separate from a ready Wisdom on the tree
    blue_bonus: dict[str, int] = field(default_factory=dict)  # spent tree, for Blue's reward only
    year_start_bursts: Optional[int] = None  # actual total before the first action of this year
    bursts_lower_bound: bool = False         # missing history may conceal uses above level 5

    @property
    def chara_id(self) -> int:
        return self.card_id // 100 if self.card_id else 0

    @property
    def debut_turn(self) -> int | None:
        """The first objective race is the Make Debut; None = unknown (calendar default)."""
        return min(self.objective_turns) if self.objective_turns else None

    def projected_fans(self, base: int) -> int:
        """Estimated race payout after the deck's Fan Bonus, rounded down to whole fans."""
        return base * (100 + (self.fan_bonus or 0)) // 100

    def cap(self, stat: str) -> int:
        """The packet's stat cap when known, else the scenario default."""
        return int(self.stat_caps.get(stat) or STAT_CAPS[stat])

    @property
    def total_bursts(self) -> int:
        return self.bursts_done if self.bursts_done is not None else sum(self.goddess_levels.values())

    @property
    def tree_colors(self) -> list[Color]:
        return [f.color for f in self.tree]

    @property
    def next_slot(self) -> int:
        return len(self.tree)
