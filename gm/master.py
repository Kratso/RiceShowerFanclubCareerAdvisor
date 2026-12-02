"""Optional read-only loader for the game's master.mdb (SQLite).

Everything the parser needs from the game database, loaded once into small
dicts. When master.mdb is missing (another PC, CI, tests) every lookup falls
back to the formulas worked out in docs/packet_schema.md, so the parser still
gives correct tree colours, types and bonuses; only support-card types/names
and objective-race turns need the real file.

Path, first match wins:
  1. env var GM_MASTER_MDB
  2. `master_mdb:` in config.yaml
  3. %USERPROFILE%\\AppData\\LocalLow\\Cygames\\Umamusume\\master\\master.mdb
"""
from __future__ import annotations

import os
import sqlite3
from dataclasses import dataclass
from pathlib import Path

from .mechanics import Color, FragType

ENV_VAR = "GM_MASTER_MDB"
DEFAULT_PATH = Path.home() / "AppData" / "LocalLow" / "Cygames" / "Umamusume" / "master" / "master.mdb"

GODDESS_COLOR = {9040: Color.RED, 9041: Color.BLUE, 9042: Color.YELLOW}   # Darley / Godolphin / Byerley
COLOR_GODDESS = {c: cid for cid, c in GODDESS_COLOR.items()}
FRAG_TYPES = [FragType.SPD, FragType.STA, FragType.POW, FragType.GUTS, FragType.WIT, FragType.SP]
STAT_TARGET = {1: FragType.SPD, 2: FragType.STA, 3: FragType.POW, 4: FragType.GUTS, 5: FragType.WIT, 30: FragType.SP}

# support_card_data.command_id -> card type; support_card_type 2/3 = friend/group
CARD_COMMAND_TYPE = {101: "speed", 105: "stamina", 102: "power", 103: "guts", 106: "wit"}
RACE_CONDITION = 1               # single_mode_route_race.condition_type: a fixed objective race
SPRACE_TURNS = (24, 48, 72)     # single_mode_venus_sprace_data, the GM year-end races


def spirit_formula(spirit_id: int) -> tuple[Color, FragType] | None:
    """spirit_id -> (colour, type) without the database (checked against all 18 ids)."""
    if spirit_id in GODDESS_COLOR:            # node 15 (Wisdom) uses the goddess chara_id
        return None
    if spirit_id < 1:
        return None
    colour, typ = divmod(spirit_id - 1, 8)
    if colour > 2 or typ > 5:
        return None
    return [Color.RED, Color.BLUE, Color.YELLOW][colour], FRAG_TYPES[typ]


def effect_formula(effect_group_id: int) -> tuple[FragType, int] | None:
    """effect_group_id = 10*(type+1)+k -> (stat, bonus). k=1 fragment +1; k=2/3 same-colour +2; k=4/5 mixed +3."""
    t, k = divmod(effect_group_id, 10)
    if not 1 <= t <= 6 or not 1 <= k <= 5:
        return None
    return FRAG_TYPES[t - 1], {1: 1, 2: 2, 3: 2, 4: 3, 5: 3}[k]


@dataclass(frozen=True)
class CardInfo:
    card_id: int
    card_type: str          # speed | stamina | power | guts | wit | friend | group
    chara_id: int = 0
    name: str = ""

    @property
    def is_friend(self) -> bool:
        return self.card_type in ("friend", "group")

    @property
    def is_ancestors(self) -> bool:
        """'Progenitors and Guides': the group card whose chara is a goddess."""
        return self.chara_id in GODDESS_COLOR or "Progenitors" in self.name


def resolve_path(config: dict | None = None) -> Path:
    env = os.environ.get(ENV_VAR)
    if env:
        return Path(env)
    if config and config.get("master_mdb"):
        return Path(os.path.expandvars(str(config["master_mdb"]))).expanduser()
    return DEFAULT_PATH


class Master:
    """Lookups with formula fallbacks. `available` says whether master.mdb was read."""

    def __init__(self, path: str | Path | None = None):
        self.path = Path(path) if path else None
        self.available = False
        self.error = ""
        self.spirits: dict[int, tuple[Color, FragType]] = {}
        self.effects: dict[int, tuple[FragType, int]] = {}
        self.cards: dict[int, CardInfo] = {}
        self.route_races: dict[int, tuple[int, int, int]] = {}   # route_race id -> (turn, condition id, condition type)
        self.route_distances: dict[int, int] = {}           # route_race id -> race distance (m), race objectives only
        self.sprace_turns: tuple[int, ...] = SPRACE_TURNS
        self.crystal_groups: dict[tuple[int, int], tuple[int, int, int]] = {}  # (chara, level) -> (passive, active, turns)
        self.chara_names: dict[int, str] = {}
        if self.path and self.path.is_file():
            try:
                self._load()
                self.available = True
            except sqlite3.Error as e:      # locked / schema changed: run on formulas
                self.error = f"{type(e).__name__}: {e}"

    def _load(self) -> None:
        uri = f"file:{self.path.as_posix()}?mode=ro"
        con = sqlite3.connect(uri, uri=True)
        try:
            q = con.execute
            for sid, chara, group in q("select spirit_id, chara_id, bonus_group from single_mode_venus_spirit_group"):
                if chara in GODDESS_COLOR and 1 <= group <= 6:
                    self.spirits[sid] = (GODDESS_COLOR[chara], FRAG_TYPES[group - 1])
            for gid, etype, target, value in q(
                    "select spirit_effect_group_id, effect_type, effect_value_1, effect_value_2 "
                    "from single_mode_venus_spirit_effect"):
                if etype == 1 and target in STAT_TARGET:
                    self.effects[gid] = (STAT_TARGET[target], value)
            names = dict(q('select "index", text from text_data where category = 75'))
            for cid, ctype, cmd, chara in q(
                    "select id, support_card_type, command_id, chara_id from support_card_data"):
                kind = {2: "friend", 3: "group"}.get(ctype) or CARD_COMMAND_TYPE.get(cmd, "")
                self.cards[cid] = CardInfo(cid, kind, chara, names.get(cid, ""))
            for rid, turn, cond, ctype in q(
                    "select id, turn, condition_id, condition_type from single_mode_route_race"):
                self.route_races[rid] = (turn, cond, ctype)
            turns = tuple(t for (t,) in q("select turn_num from single_mode_venus_sprace_data order by turn_num"))
            if turns:
                self.sprace_turns = turns
            for chara, lvl, passive, active, aturns in q(
                    "select chara_id, venus_level, passive_effect_group_id, active_effect_group_id, "
                    "active_effect_turn from single_mode_venus_crystal_group"):
                self.crystal_groups[(chara, lvl)] = (passive, active, aturns)
            self.chara_names = dict(q('select "index", text from text_data where category = 6'))
            try:    # objective race distances (condition_type 1: condition_id = single_mode_program id)
                self.route_distances = dict(q(
                    "select rr.id, cs.distance from single_mode_route_race rr "
                    "join single_mode_program p on p.id = rr.condition_id "
                    "join race_instance ri on ri.id = p.race_instance_id "
                    "join race r on r.id = ri.race_id "
                    "join race_course_set cs on cs.id = r.course_set "
                    "where rr.condition_type = 1"))
            except sqlite3.Error:
                self.route_distances = {}
        finally:
            con.close()

    # ------------------------------------------------------------ lookups

    def spirit(self, spirit_id: int) -> tuple[Color, FragType] | None:
        return self.spirits.get(spirit_id) or spirit_formula(spirit_id)

    def effect(self, effect_group_id: int) -> tuple[FragType, int] | None:
        return self.effects.get(effect_group_id) or effect_formula(effect_group_id)

    def card(self, card_id: int) -> CardInfo | None:
        return self.cards.get(card_id)

    def objective_turns(self, route_race_ids) -> dict[int, int]:
        """Career-objective race turns -> program id, for the run's route_race_id_array.

        Only condition_type 1 is a fixed race on that turn. Other types are goals with a
        deadline turn, not a race: 3 = fan count by that turn (e.g. Inari One's "3000 fans"
        on turn 24), and 2 / 7 / 8 / 9 are other result or fan conditions."""
        out = {}
        for rid in route_race_ids or ():
            turn, cond, ctype = self.route_races.get(rid, (None, None, None))
            if ctype == RACE_CONDITION:
                out[turn] = cond
        return out


    def objective_distances(self, route_race_ids) -> list[int]:
        """Distances (m) of the run's objective races, in route order (empty without master.mdb)."""
        return [self.route_distances[r] for r in route_race_ids or () if r in self.route_distances]


_cache: dict[str, Master] = {}


def get_master(path: str | Path | None = None, config: dict | None = None) -> Master:
    """Shared instance per path (the tables are read once)."""
    p = Path(path) if path else resolve_path(config)
    key = str(p)
    if key not in _cache:
        _cache[key] = Master(p)
    return _cache[key]


def no_master() -> Master:
    """A Master with no database: formulas only (tests, or when the file is absent)."""
    return Master(None)
