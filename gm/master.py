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
import re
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
RESULT_CONDITION = 2             # finish <= value_1 in value_2 races of grade condition_id (or better) by the turn
FANS_CONDITION = 3               # at least value_1 fans by the turn
CAREER_PERMISSIONS = {1: (1,), 2: (2,), 3: (2, 3), 4: (3,)}   # race_permission -> career years (5 = scenario finals)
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


@dataclass(frozen=True)
class SkillTags:
    """What a skill's activation conditions require; empty = no requirement (a general skill)."""
    styles: frozenset = frozenset()      # STYLES names: nige / senko / sashi / oikomi
    distances: frozenset = frozenset()   # DISTANCES names: short / mile / middle / long
    grounds: frozenset = frozenset()     # turf / dirt
    tracks: frozenset = frozenset()      # racecourse ids (track_id: 10005 Nakayama, 10006 Tokyo, ...)


ANY_SKILL = SkillTags()


@dataclass(frozen=True)
class SkillMeta:
    """skill_data row, as the shop needs it. group_rate: tier in the group (1 = ○ / white,
    2 = ◎ or gold, 3 = gold after ◎; negative = × debuff, never bought). tags: tag_id parts
    (10x style, 20x distance, 30x race phase, 40x stat, 50x ground, 6xx course / season /
    weather). abilities: (ability_type, target_type) per effect (target 1 = self).
    order: disp_order, the skill's place in the game's own lists."""
    id: int
    group: int
    rarity: int
    group_rate: int
    tags: frozenset
    category: int          # 0 = passive (green)
    condition: str
    abilities: tuple
    order: int = 0
_STYLE_BY_ID = {1: "nige", 2: "senko", 3: "sashi", 4: "oikomi"}
_DIST_BY_ID = {1: "short", 2: "mile", 3: "middle", 4: "long"}
_GROUND_BY_ID = {1: "turf", 2: "dirt"}


def skill_tags_of(condition: str) -> SkillTags:
    """Styles / distances / grounds named in a skill condition string
    (`running_style==2&distance_type==3`, alternatives joined by `@`)."""
    def ids(key, table):
        return frozenset(table[int(m)] for m in re.findall(key + r"==(\d)", condition) if int(m) in table)
    return SkillTags(ids("running_style", _STYLE_BY_ID), ids("distance_type", _DIST_BY_ID),
                     ids("ground_type", _GROUND_BY_ID),
                     frozenset(int(m) for m in re.findall(r"track_id==(\d+)", condition)))


VELOCITY_ABILITIES = (21, 22, 27)           # skill_data ability_type: current speed (21, 22), target speed (27)
RAMONU_WIT = 30134                          # [Radiant] Mejiro Ramonu: Training Effectiveness per velocity skill
RACE_BONUS_EFFECT = 15                      # support_card_effect_table.type: Race Bonus
FAN_BONUS_EFFECT = 16
HINT_LEVEL_EFFECT = 17                      # support_card_effect_table.type: Hint Lv Up (extra levels per hint)
CARD_EFFECTS = (RACE_BONUS_EFFECT, FAN_BONUS_EFFECT, HINT_LEVEL_EFFECT)
# single_mode_hint_gain hint_gain_type 1 (the card's stat hint): hint_value_1 -> stat
HINT_STAT = {1: "speed", 2: "stamina", 3: "power", 4: "guts", 5: "wit", 30: "sp"}
EFFECT_LEVELS = (1, 5, 10, 15, 20, 25, 30, 35, 40, 45, 50)   # init, limit_lv5 .. limit_lv50
CARD_BASE_MAX_LEVEL = {1: 20, 2: 25, 3: 30}  # R / SR / SSR at 0 limit breaks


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
        self.mob_names: dict[int, str] = {}
        self.story_names: dict[int, str] = {}       # text_data 181: event titles by story_id (M5)
        self.support_chains: dict[int, dict[int, tuple[int, int]]] = {}  # card -> story -> (step, total)
        self.skill_names: dict[int, str] = {}       # text_data 47
        self.condition_names: dict[int, str] = {}   # text_data 142: Practice Perfect, Night Owl, ...
        self.card_names: dict[int, str] = {}        # text_data 75
        # Race Bonus (support_card_effect_table type 15) per card: (rarity, effect row, unique effect)
        self.card_race_rows: dict[int, tuple[int, tuple | None, tuple | None]] = {}
        self.card_fan_rows: dict[int, tuple | None] = {}
        self.card_hint_rows: dict[int, tuple | None] = {}           # Hint Lv Up (type 17) effect row per card
        self.card_levels: dict[int, list[tuple[int, int]]] = {}   # rarity -> [(level, total_exp)]
        # Skill conditions (skill_data.condition_1/2): which styles / distances / grounds a skill
        # needs (empty = any). Card hint skills: single_mode_hint_gain, hint_gain_type 0.
        self.skill_tags: dict[int, SkillTags] = {}
        self.card_hint_skills: dict[int, tuple[int, ...]] = {}
        self.card_hint_stats: dict[int, dict[str, int]] = {}    # hint_gain_type 1: the card's stat/SP hint
        self.skill_cost: dict[int, int] = {}                    # single_mode_skill_need_point
        self.skill_group: dict[int, tuple[int, int]] = {}       # skill id -> (group_id, rarity), as skill_tips_array keys
        self.skill_grade: dict[int, int] = {}                   # skill_data.grade_value: the skill's share of the rating
        self.rank_bands: list[tuple[int, int, int]] = []        # single_mode_rank: (rank, min rating, max rating)
        self.program_base: dict[int, int] = {}      # single_mode_program id -> base program (objective copies)
        self.program_min_fans: dict[int, int] = {}
        self.program_info: dict[int, tuple[int, int, int, int]] = {}   # program -> (permission, month, half, grade)
        self.program_course: dict[int, tuple[str, int, int, int]] = {}  # program -> (name, distance m, ground 1 turf / 2 dirt, fan_set_id)
        self.program_course_set: dict[int, int] = {}
        self.fan_counts: dict[int, dict[int, int]] = {}                # fan_set_id -> {finish (1-based): fans}
        self.route_goals: dict[int, tuple[int, int, int, int, int, int]] = {}   # route_race id -> (turn, sort, type, cond, v1, v2)
        self.velocity_skills: set[int] = set()     # skills with a target-speed effect (ability_type 27)
        self.course_part_skills: set[int] = set()  # white / gold skills for corners / straights (Corner Adept, Medium Straightaways...)
        # Milestone 7: the skill shop. skill id -> SkillMeta; group id -> its skills by tier;
        # trainee card -> [(skill id, talent rank needed)] (available_skill_set); evolutions per
        # trainee card: [(evolved skill id, talent rank, [(num, sub_num, condition id)])].
        self.skill_meta: dict[int, SkillMeta] = {}
        self.skill_groups: dict[int, list[int]] = {}
        self.skill_spark: dict[int, int] = {}      # skill group -> its white spark, as preset target keys (gm.spark_rating)
        self.spark_skills: dict[int, int] = {}     # ordinary or enhanced preset key -> exact skill it hints
        self.card_skill_set: dict[int, list[tuple[int, int]]] = {}
        self.upgrades: dict[int, list[tuple[int, int, list[tuple[int, int, int]]]]] = {}
        self.upgrade_text: dict[int, str] = {}       # text_data 290: evolution condition texts
        # Team Trials activations (gm.activation): skill id -> (precondition_1, condition_1, Wit roll
        # (activate_lot)); course set -> (track id, distance, ground, turn), race instance -> course set.
        self.skill_trigger: dict[int, tuple[str, str, bool]] = {}
        self.course_sets: dict[int, tuple[int, int, int, int]] = {}
        self.instance_course: dict[int, int] = {}
        if self.path and self.path.is_file():
            try:
                self._load()
                self.available = True
            except sqlite3.Error as e:      # locked / schema changed: run on formulas
                self.error = f"{type(e).__name__}: {e}"

    def problem(self) -> str:
        """Why the game database isn't used and what to do about it; "" when it is (or none was asked for).
        The user's folder is written %USERPROFILE%: reports carrying this line are sent to others."""
        if self.available or self.path is None:
            return ""
        path = str(self.path)
        home = str(Path.home())
        if path.lower().startswith(home.lower()):
            path = "%USERPROFILE%" + path[len(home):]
        found = self.path.is_file()
        what = f"couldn't be read ({self.error or 'it was missing at startup'}): {path}." if found else f"wasn't found at {path}."
        fix = ("Restart the advisor. If this stays, update the game and the advisor." if found else
               "Start the game once so it downloads its data. If it is installed elsewhere, set master_mdb in "
               "config.yaml to the file and restart the advisor.")
        return (f"The game database (master.mdb) {what} Names, fan counts, Race Bonus and skill fit are missing, "
                f"so the advice is less reliable. {fix}")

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
            self.card_names = names
            self.story_names = dict(q('select "index", text from text_data where category = 181'))
            self.skill_names = dict(q('select "index", text from text_data where category = 47'))
            self.condition_names = dict(q('select "index", text from text_data where category = 142'))
            for cid, ctype, cmd, chara in q(
                    "select id, support_card_type, command_id, chara_id from support_card_data"):
                kind = {2: "friend", 3: "group"}.get(ctype) or CARD_COMMAND_TYPE.get(cmd, "")
                self.cards[cid] = CardInfo(cid, kind, chara, names.get(cid, ""))
            # Group cards use the same progress fields for outings.
            try:
                for cid, story, step, total in q(
                        "select support_card_id, story_id, show_progress_1, show_progress_2 from single_mode_story_data s "
                        "join support_card_data c on c.id = s.support_card_id where c.support_card_type = 1 "
                        "and show_progress_2 > 1 and show_progress_1 between 1 and show_progress_2"):
                    self.support_chains.setdefault(cid, {})[story] = (step, total)
            except sqlite3.Error:
                pass  # older databases without story progress
            for rid, turn, cond, ctype in q(
                    "select id, turn, condition_id, condition_type from single_mode_route_race"):
                self.route_races[rid] = (turn, cond, ctype)
            for row in q("select id, turn, sort_id, condition_type, condition_id, condition_value_1, "
                         "condition_value_2 from single_mode_route_race"):
                self.route_goals[row[0]] = row[1:]
            turns = tuple(t for (t,) in q("select turn_num from single_mode_venus_sprace_data order by turn_num"))
            if turns:
                self.sprace_turns = turns
            for chara, lvl, passive, active, aturns in q(
                    "select chara_id, venus_level, passive_effect_group_id, active_effect_group_id, "
                    "active_effect_turn from single_mode_venus_crystal_group"):
                self.crystal_groups[(chara, lvl)] = (passive, active, aturns)
            self.chara_names = dict(q('select "index", text from text_data where category = 6'))
            self.mob_names = dict(q('select "index", text from text_data where category = 59'))
            self._load_race_bonus(q)
            try:
                self.program_base = {i: b for i, b in q("select id, base_program_id from single_mode_program") if b}
                self.program_info = {r[0]: r[1:] for r in q(
                    "select p.id, p.race_permission, p.month, p.half, r.grade from single_mode_program p "
                    "join race_instance ri on ri.id = p.race_instance_id join race r on r.id = ri.race_id")}
            except sqlite3.Error:
                self.program_base, self.program_info = {}, {}
            try:
                self.program_min_fans = dict(q("select id, need_fan_count from single_mode_program"))
            except sqlite3.Error:
                pass  # Older or partial databases can still supply courses and grades.
            try:    # race-list data (Milestone 6): name, course, fans by finish
                names = dict(q('select "index", text from text_data where category = 28'))
                self.program_course_set = dict(q(
                    "select p.id, r.course_set from single_mode_program p "
                    "join race_instance ri on ri.id = p.race_instance_id join race r on r.id = ri.race_id"))
                self.program_course = {pid: (names.get(ri, f"race {pid}"), dist, ground, fset) for pid, ri, dist, ground, fset in q(
                    "select p.id, p.race_instance_id, cs.distance, cs.ground, p.fan_set_id from single_mode_program p "
                    "join race_instance ri on ri.id = p.race_instance_id join race r on r.id = ri.race_id "
                    "join race_course_set cs on cs.id = r.course_set")}
                for fset, order, fans in q("select fan_set_id, \"order\", fan_count from single_mode_fan_count"):
                    self.fan_counts.setdefault(fset, {})[order] = fans
            except sqlite3.Error:
                self.program_course, self.fan_counts = {}, {}
            self._load_skill_tags(q)
            self._load_skill_shop(q)
            try:    # the rating (gm.rating): each skill's grade value, and the rating band of each grade
                self.skill_grade = dict(q("select id, grade_value from skill_data"))
                self.rank_bands = [tuple(r) for r in q("select id, min_value, max_value from single_mode_rank order by id")]
            except sqlite3.Error:
                self.skill_grade, self.rank_bands = {}, []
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

    def _load_race_bonus(self, q) -> None:
        try:
            rows: dict[int, dict[int, tuple]] = {t: {} for t in CARD_EFFECTS}
            for r in q("select type, id, init, limit_lv5, limit_lv10, limit_lv15, limit_lv20, limit_lv25, "
                       "limit_lv30, limit_lv35, limit_lv40, limit_lv45, limit_lv50 from support_card_effect_table "
                       f"where type in {CARD_EFFECTS}"):
                rows[r[0]][r[1]] = r[2:]
            uniq = {r[0]: r[1:] for r in q(
                "select id, lv, type_0, value_0, type_1, value_1 from support_card_unique_effect")}
            for cid, rarity, eff, uni in q(
                    "select id, rarity, effect_table_id, unique_effect_id from support_card_data"):
                self.card_race_rows[cid] = (rarity, rows[RACE_BONUS_EFFECT].get(eff), uniq.get(uni))
                self.card_fan_rows[cid] = rows[FAN_BONUS_EFFECT].get(eff)
                self.card_hint_rows[cid] = rows[HINT_LEVEL_EFFECT].get(eff)
            for rarity, lvl, exp in q("select rarity, level, total_exp from support_card_level order by level"):
                self.card_levels.setdefault(rarity, []).append((lvl, exp))
        except sqlite3.Error:
            self.card_race_rows, self.card_levels, self.card_hint_rows = {}, {}, {}
            self.card_fan_rows = {}

    def _load_skill_tags(self, q) -> None:
        try:
            ab = ", ".join(f"ability_type_{i}_{j}, float_ability_value_{i}_{j}, target_type_{i}_{j}"
                           for i in (1, 2) for j in (1, 2, 3))
            for row in q(f"select id, condition_1, condition_2, group_id, rarity, {ab} from skill_data"):
                sid, c1, c2, grp, rar = row[:5]
                self.skill_tags[sid] = skill_tags_of(f"{c1 or ''} {c2 or ''}")
                self.skill_group[sid] = (grp, rar)
                # Ramonu counts any skill that raises the trainee's own speed: target or current
                # speed, on herself (target_type 1), not a debuff on rivals or a × skill.
                abilities = zip(row[5::3], row[6::3], row[7::3])
                if any(a in VELOCITY_ABILITIES and (v or 0) > 0 and tt == 1 for a, v, tt in abilities):
                    self.velocity_skills.add(sid)
                if rar <= 2 and re.search(r"corner_random|straight_random|corner==|is_straight|straight_front_type",
                                          f"{c1 or ''} {c2 or ''}"):
                    self.course_part_skills.add(sid)
            hints: dict[int, list[int]] = {}
            for cid, sid in q("select support_card_id, hint_value_1 from single_mode_hint_gain "
                              "where hint_gain_type = 0 order by id"):
                hints.setdefault(cid, []).append(sid)
            self.card_hint_skills = {c: tuple(v) for c, v in hints.items()}
            for cid, stat, amount in q("select support_card_id, hint_value_1, hint_value_2 from single_mode_hint_gain "
                                       "where hint_gain_type = 1 order by id"):
                if stat in HINT_STAT:
                    self.card_hint_stats.setdefault(cid, {})[HINT_STAT[stat]] = amount
            self.skill_cost = dict(q("select id, need_skill_point from single_mode_skill_need_point"))
        except sqlite3.Error:
            self.skill_tags, self.card_hint_skills, self.card_hint_stats = {}, {}, {}

    def _load_skill_shop(self, q) -> None:
        try:
            for row in q("select id, group_id, rarity, group_rate, tag_id, skill_category, condition_1, condition_2, "
                         "ability_type_1_1, target_type_1_1, ability_type_1_2, target_type_1_2, "
                         "ability_type_1_3, target_type_1_3, ability_type_2_1, target_type_2_1, disp_order from skill_data"):
                sid, grp, rar, rate, tag, cat, c1, c2 = row[:8]
                abil = tuple((a, t) for a, t in zip(row[8:-1:2], row[9:-1:2]) if a)
                self.skill_meta[sid] = SkillMeta(sid, grp, rar, rate, frozenset((tag or "").split("/")) - {""},
                                                 cat, f"{c1 or ''} {c2 or ''}".strip(), abil, row[-1] or 0)
                self.skill_groups.setdefault(grp, []).append(sid)
            for ids in self.skill_groups.values():
                ids.sort(key=lambda s: self.skill_meta[s].group_rate)
            try:    # enhanced scenario sparks hint the same skill as the plain one: keep the plain (lowest)
                for key, sid in q("select distinct f.factor_group_id, e.value_1 from succession_factor f "
                                  "join succession_factor_effect e using(factor_group_id) "
                                  "where f.factor_type = 4 and e.target_type = 41 order by f.factor_group_id"):
                    if sid in self.skill_meta:
                        self.skill_spark.setdefault(self.skill_meta[sid].group, key - 20000)
                        self.spark_skills[key - 20000] = sid
            except sqlite3.Error:
                self.skill_spark = {}
                self.spark_skills = {}
            for card, sid, rank in q("select c.id, a.skill_id, a.need_rank from card_data c "
                                     "join available_skill_set a on a.available_skill_set_id = c.available_skill_set_id"):
                self.card_skill_set.setdefault(card, []).append((sid, rank))
            conds: dict[int, list[tuple[int, int, int]]] = {}
            for cid, desc, num, sub in q("select id, description_id, num, sub_num from skill_upgrade_condition"):
                conds.setdefault(desc, []).append((num, sub, cid))
            for did, card, rank, sid in q("select id, card_id, rank, skill_id from skill_upgrade_description"):
                self.upgrades.setdefault(card, []).append((sid, rank, sorted(conds.get(did, []))))
            self.upgrade_text = dict(q('select "index", text from text_data where category = 290'))
            for sid, pre, c1, lot in q("select id, precondition_1, condition_1, activate_lot from skill_data"):
                self.skill_trigger[sid] = (pre or "", c1 or "", bool(lot))
            for cid, track, dist, ground, turn in q("select id, race_track_id, distance, ground, turn from race_course_set"):
                self.course_sets[cid] = (track, dist, ground, turn)
            self.instance_course = dict(q("select i.id, r.course_set from race_instance i join race r on r.id = i.race_id"))
        except sqlite3.Error:
            self.skill_meta, self.skill_groups, self.card_skill_set, self.upgrades = {}, {}, {}, {}

    def card_hint_tags(self, card_id: int) -> tuple:
        """Tags of the skills this support card can hint (empty when unknown)."""
        return tuple(self.skill_tags.get(s, ANY_SKILL) for s in self.card_hint_skills.get(card_id, ()))

    def card_level(self, rarity: int, exp: int, limit_break: int) -> int:
        """Card level from its exp, capped by its limit break (R 20, SR 25, SSR 30, +5 per LB)."""
        lvl = max((l for l, e in self.card_levels.get(rarity, ()) if e <= exp), default=1)
        return min(lvl, CARD_BASE_MAX_LEVEL.get(rarity, 30) + 5 * limit_break)

    def card_race_bonus(self, card_id: int, exp: int, limit_break: int) -> int:
        """Race Bonus (%) of one support card at its level: the effect table read at the level
        (-1 = between the defined levels, linear, floored; 0 before the first) + the card's
        unique effect once its level is reached. Checked on the recorded runs: GUR / WBC / SWBC
        rewards = base x (1 + deck total), x1.35 more on a Red anchor, within 1 point."""
        rarity, row, uniq = self.card_race_rows.get(card_id, (3, None, None))
        lvl = self.card_level(rarity, exp, limit_break)
        return _effect_at(row, lvl) + _unique(uniq, lvl, RACE_BONUS_EFFECT)

    def card_fan_bonus(self, card_id: int, exp: int, limit_break: int) -> int:
        """Fan Bonus (%) from this card at its current level."""
        rarity, _, uniq = self.card_race_rows.get(card_id, (3, None, None))
        lvl = self.card_level(rarity, exp, limit_break)
        return _effect_at(self.card_fan_rows.get(card_id), lvl) + _unique(uniq, lvl, FAN_BONUS_EFFECT)

    def card_hint_levels(self, card_id: int, exp: int, limit_break: int) -> int:
        """Hint levels one hint from this card gives: 1 + its Hint Lv Up at its level (+ unique
        effect). Checked on the recorded runs: +1 from a card without it, +3 / +5 from cards
        with Hint Lv Up 2 / 4."""
        rarity, _, uniq = self.card_race_rows.get(card_id, (3, None, None))
        lvl = self.card_level(rarity, exp, limit_break)
        return 1 + _effect_at(self.card_hint_rows.get(card_id), lvl) + _unique(uniq, lvl, HINT_LEVEL_EFFECT)

    def card_hint_pool(self, card_id: int) -> tuple:
        """The skills this card can hint, as (skill id, SkillTags) pairs (empty when unknown)."""
        return tuple((s, self.skill_tags.get(s, ANY_SKILL)) for s in self.card_hint_skills.get(card_id, ()))

    def race_bonus(self, support_card_array) -> int | None:
        """The deck's total Race Bonus (%), the borrowed card included. None without master.mdb."""
        return self._deck_bonus(support_card_array, self.card_race_bonus)

    def fan_bonus(self, support_card_array) -> int | None:
        """Total Fan Bonus (%) from all supports, including the borrowed card."""
        return self._deck_bonus(support_card_array, self.card_fan_bonus)

    def _deck_bonus(self, support_card_array, card_bonus) -> int | None:
        if not self.card_race_rows or not support_card_array:
            return None
        return sum(card_bonus(int(c.get("support_card_id") or 0), int(c.get("exp") or 0),
                              int(c.get("limit_break_count") or 0)) for c in support_card_array)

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


    def objective_places(self, route_race_ids) -> dict[int, tuple[int, int]]:
        """Objective race turn -> (program id, the finish it needs; 0 = just run it)."""
        out = {}
        for rid in route_race_ids or ():
            g = self.route_goals.get(rid)
            if g and g[2] == RACE_CONDITION:
                out[g[0]] = (g[3], g[4])
        return out

    def run_goals(self, route_race_ids) -> list[dict]:
        """The run's non-race objectives: fan counts and race-result counts with their deadline
        turn, and the turn after which results count (the objective before it in the route)."""
        rows = sorted((self.route_goals[r] for r in route_race_ids or () if r in self.route_goals),
                      key=lambda g: (g[1], g[0]))
        out, prev = [], 0
        for turn, _sort, ctype, cond, v1, v2 in rows:
            if ctype == FANS_CONDITION:
                out.append({"kind": "fans", "turn": turn, "fans": v1, "since": prev})
            elif ctype == RESULT_CONDITION:
                out.append({"kind": "results", "turn": turn, "grade": cond, "place": v1, "count": v2, "since": prev})
            prev = turn
        return out

    def career_program(self, program_id: int) -> tuple[int, int, int, int] | None:
        """(permission, month, half, grade) of a career race (objective copies resolve to their base);
        None for scenario races (year-end, finals) and unknown ids."""
        info = self.program_info.get(self.program_base.get(program_id, program_id)) or self.program_info.get(program_id)
        return info if info and info[0] in CAREER_PERMISSIONS else None

    def required_fans(self, program: int) -> int:
        return self.program_min_fans.get(self.program_base.get(program, program),
                                         self.program_min_fans.get(program, 0))

    def winning_fans(self, program: int, fallback: int = 0) -> int:
        course = self.program_course.get(program) or self.program_course.get(self.program_base.get(program))
        return self.fan_counts.get(course[3], {}).get(1, fallback) if course else fallback

    def career_calendar(self) -> dict[int, list[int]]:
        """Scheduled optional programs by turn, excluding route copies and debuts."""
        out = {}
        for pid, (perm, month, half, grade) in self.program_info.items():
            if pid in self.program_base or not 0 < grade < 900:
                continue
            for year in CAREER_PERMISSIONS.get(perm, ()):
                turn = (year - 1) * 24 + (month - 1) * 2 + half
                out.setdefault(turn, []).append(pid)
        return out

    def race_turns_by_grade(self, grade: int) -> set[int]:
        """Career turns with a race of `grade` or better (lower number = higher grade: 100 = G1)."""
        out = set()
        for perm, month, half, g in self.program_info.values():
            if perm in CAREER_PERMISSIONS and 0 < g <= grade:
                for year in CAREER_PERMISSIONS[perm]:
                    out.add((year - 1) * 24 + (month - 1) * 2 + half)
        return out

    def objective_distances(self, route_race_ids) -> list[int]:
        """Distances (m) of the run's objective races, in route order (empty without master.mdb)."""
        return [self.route_distances[r] for r in route_race_ids or () if r in self.route_distances]


_cache: dict[str, Master] = {}


def _effect_at(row, lvl: int) -> int:
    """A support card effect row (init, lv5 .. lv50) read at a card level: -1 = between the
    defined levels (linear, floored), 0 before the first defined level."""
    if not row:
        return 0
    pts = [(l, x) for l, x in zip(EFFECT_LEVELS, row) if x != -1]
    if not pts or lvl < pts[0][0]:
        return 0
    for (l0, v0), (l1, v1) in zip(pts, pts[1:]):
        if l0 <= lvl < l1:
            return v0 + (v1 - v0) * (lvl - l0) // (l1 - l0)
    return pts[-1][1]


def _unique(uniq, lvl: int, effect: int) -> int:
    """A card's unique effect value for `effect` once its level is reached."""
    if not uniq or lvl < uniq[0]:
        return 0
    return (uniq[2] if uniq[1] == effect else 0) + (uniq[4] if uniq[3] == effect else 0)


def publish_master(candidate: Master) -> None:
    """Replace the shared lookup only after the new database passed validation."""
    if candidate.available:
        _cache[str(candidate.path.resolve())] = candidate


def published(old: Master) -> Master:
    """The database read since `old` failed to load (the file appeared later), else `old`."""
    return _cache.get(str(old.path.resolve()), old) if old.path and not old.available else old


def get_master(path: str | Path | None = None, config: dict | None = None) -> Master:
    """Shared instance per path (the tables are read once)."""
    p = Path(path) if path else resolve_path(config)
    key = str(Path(p).resolve())
    if key not in _cache:
        _cache.setdefault(key, Master(p))
    return _cache[key]


def no_master() -> Master:
    """A Master with no database: formulas only (tests, or when the file is absent)."""
    return Master(None)
