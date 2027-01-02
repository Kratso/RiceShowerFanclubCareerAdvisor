"""Scorer: ranks every available action and explains why.

Score units are "weighted stat points". Every coefficient lives in config.yaml.
A transparent linear model so each term can be seen and tuned. Milestone 8 (gm/lookahead.py,
`lookahead:` in config.yaml) adds a `lookahead` term per option: a few-turn rollout of energy
over the calendar (forced races, summer camp, the end of the run, a held Red's anchor energy).

v2 (after the VF / NexusPace transcripts): pacing-aware fragment value, Red
anchor trees, Blue SP-per-head and Yellow new-rainbow absorb rules, Ancestors
colour pick, and "don't carry a full tree into an objective race".

v3 = Milestone 3 ("scorer v2"), checked against a recorded run with
tools/compare.py (report in docs/scorer_v2_report.md):

* Wisdom-ready turns rank composites, "absorb <colour> + <action>" against
  "hold + <action>". The colour is the packet's (`state.wisdom_color`), not a guess.
  - absorb = Wisdom level value (below) + the colour's one-turn effect on that action:
    Blue: 20 SP per support card on the facility (25 for Wit cards) plus the board's SP
      bonus, and a hint per card. NPC partners (ids >= 101) are NOT heads: after every
      Blue absorb in the capture each card on a facility got a hint and no NPC did, and
      the realised SP was +20 for one card + one NPC (turn 44) and +40 for two cards (turn 9).
    Yellow: each support card that becomes a rainbow (friendship) this turn.
    Red: +50 energy, max mood, and +35% scenario race rewards on anchor turns 48/72/78
      (the year-end races run automatically at the end of 24/48/72, so any action on
      the anchor turn gets it; the GM final is the race on 78).
  - hold = the same level value (one turn less of training bonus) + what waiting can
    gain - the next turn's lost fragments (a full tree takes nothing). Red is held only
    for a real anchor within `absorb.red_hold_max` turns; a Red that missed its anchor
    is an energy / pacing pop. Blue/Yellow waiting is worth roughly the VF threshold
    (3 heads / 3 new rainbows minus a half), so 3+ absorbs and 2 is about even.
* Wisdom level value as a function of turn: remaining training turns x the extra
  training bonus %, plus the goddess's own level effect, plus end thresholds
  (year-end race gate level >= year at 24/48/72, level 4/5 by the turn-77 event,
  levels summing to 12, all three at 3+). A goddess at level 5 gains no level.
* Fragment progress uses the expected value of the next Wisdom (the function above,
  over the colour probabilities) instead of a constant.
* Races: career objectives and Team Trials fan pacing for unique skill levels.
* Facility level progress for trainings below Lv5.
* Rest / outing / race energy: nominal values from config.yaml (the packet has no preview).
  Progenitors' extra fragment is an expected value (+0.5 shard): in the capture 5 of
  12 trainings with Progenitors gave one extra fragment and none without it did.

Milestone 4 (docs/targets_report.md): stat value comes from gm.targets (per-run targets,
smooth taper, projected-shortfall boost; gains integrated along the taper). Red is also
held for an anchor a fresh tree couldn't fill by anchor-1 (`absorb.red_hold_far_max`), and
tomorrow's objective-race shards count only when a race can run and a later tree can use
them. Every config read falls back to DEFAULTS, so a partial config never raises.
"""
from __future__ import annotations

import copy
from collections import ChainMap
from dataclasses import dataclass, field

from . import calendar as cal
from . import blue
from . import lookahead
from . import pacing
from . import planner
from .mechanics import (
    ARABIAN_ENERGY_DISCOUNT_PCT, BARB_HINT_RATE_PCT, MAX_LEVEL, STAT_CAPS, TRAINING_BONUS_PCT,
    TREE_SIZE, TURK_SUPPORT_EVENT_PCT, Color, Fragment, FragType,
    colour_decides_slot, completes_crystal, expected_crystal_bonus,
    fragments_awarded, wisdom_color_from_full, wisdom_color_probs,
)
from .plan import load_plan, status_lines
from . import racelist
from .state import STATS, Command, RunState, SupportOnFacility
from .targets import StatModel, TargetStore, Targets, build_model, load_curve, race_gains, run_goal, stat_model

TYPE_TO_STAT = {
    FragType.SPD: "speed", FragType.STA: "stamina", FragType.POW: "power",
    FragType.GUTS: "guts", FragType.WIT: "wit",
}
NON_RAINBOW_TYPES = {"friend", "group"}
LEVEL_EFFECT_PCT = {Color.BLUE: BARB_HINT_RATE_PCT, Color.RED: ARABIAN_ENERGY_DISCOUNT_PCT,
                    Color.YELLOW: TURK_SUPPORT_EVENT_PCT}
YEAR_END_TURNS = (cal.GROWTH_RACE_TURN, cal.WBC_TURN, cal.SWBC_TURN)
LEVEL_EVENT_TURN = 77     # the late event that checks for a level-4/5 goddess


@dataclass
class Recommendation:
    command: Command
    score: float
    breakdown: dict[str, float] = field(default_factory=dict)
    reasons: list[str] = field(default_factory=list)
    absorb: Color | None = None   # composite: absorb this Wisdom before the action
    hold: bool = False            # composite: Wisdom ready but kept for later
    energy: int = 0               # the action's energy change (preview or nominal), for the lookahead
    wait: int = 0                 # hold composites: turns until the held Wisdom is absorbed

    @property
    def label(self) -> str:
        if self.absorb is not None:
            return f"absorb {self.absorb.value} + {self.command.id}"
        if self.hold:
            return f"hold + {self.command.id}"
        return self.command.id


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
    stats: StatModel | None = None    # Milestone 4: targets, projection, pace per stat
    event: object | None = None       # Milestone 5: gm.events.EventAdvice when an event with choices is on screen
    reminders: list = field(default_factory=list)   # Year-end checks, stat balance, Ramonu shop
    races: list = field(default_factory=list)       # Milestone 6: gm.racelist.RaceOption, best first
    race_result: object | None = None               # Milestone 6: (RaceResult, (retry?, why) | None)
    skills: object | None = None                    # Milestone 7: gm.skills.SkillAdvice
    plan: dict | None = None                        # gm.planner.outline: the next turns after the top pick


# ---------------------------------------------------------------- helpers

# Built-in values for every key the scorer reads, so a partial or stale config.yaml
# (a running panel re-reads it on every state) never raises KeyError inside advise().
DEFAULTS: dict[str, dict] = {
    "weights": {"stat": {"speed": 1.0, "stamina": 1.0, "power": 1.0, "guts": 0.8, "wit": 0.9},
                "skill_pts": 0.5, "hint": 15, "bond_per_card": 6, "bond_decay_turn": 40, "energy": 0.35,
                "energy_low_mult": 1.6, "energy_low": 50, "energy_pre_summer_mult": 1.3,
                "fail_mood_penalty": 25, "race_base": 30, "ancestors_bond_mult": 2.5},
    "fragments": {"avg_per_turn": 1.4, "wisdom_value": 160, "colour_premium": 40, "red_anchor_mult": 1.8,
                  "future_mix": {"blue": 1, "red": 1, "yellow": 1}, "wisdom_active_value": 30,
                  "wisdom_value_floor": 40, "hold_slack_mult": 0.25, "ancestors_extra_prob": 0.5},
    "absorb": {"yellow_min_new_rainbows": 2, "blue_min_cards": 2, "red_energy_below": 45, "red_hold_max": 3,
               "red_hold_far_max": 6, "max_wait_turns": 2, "red_energy": 50, "red_race_bonus": 70,
               "blue_hint_value": 0.5, "yellow_gain_frac": 0.25, "yellow_sp_per_rainbow": 6},
    "pacing": {"junior_red": False, "buffer": 1, "junior_holds": False,
               "junior_check": {"turn": 24, "bursts": 3, "shards": 4},
               "classic_check": {"turn": cal.WBC_TURN, "speed": 900, "power": 600, "wit": 600,
                                 "stamina_guts": 1000},
               "max_power_deficit": 50,
               "late_power_weight": 0.5},
    "pure_passion": {"chance": {80: 0.46, 60: 0.12}, "value": 14, "turns": 4},
    "ramonu": {"max_skills": 5, "heads": 4, "rainbow_heads": 3, "min_hint": 4, "course_part_min_hint": 3},
    "hints": {"irrelevant_mult": 0.0, "unlock": 6, "sp_mult": 1.0, "default_cost": 160},
    "bond": {"per_training": 7, "hint": 5, "turns_per_training": 4, "rainbow_turn_value": 1.5, "rainbow_at": 80},
    "mood": {"step_mult": 0.1, "horizon": 6, "train_share": 0.7, "fallback_turn_value": 30,
             "nominal": {"outing": 1, "outing:goddess": 1, "summer_outing": 1}},
}


def _sec(cfg: dict, section: str) -> ChainMap:
    """A config section with the built-in defaults behind it (missing keys never raise)."""
    return ChainMap(cfg.get(section) or {}, DEFAULTS.get(section, {}))


def _c(cfg: dict, section: str, key: str, default=None):
    return _sec(cfg, section).get(key, default)


def stat_weight(stat: str, state: RunState, cfg: dict) -> float:
    """Marginal weight of one more point of `stat` now (Milestone 4: gm.targets).

    weights.stat x smooth taper around the run's target (0 at the run's cap) x the
    Fully-Charged Power factor x the projected-shortfall boost.
    """
    return stat_model(state, cfg).weight(stat)


def gains_value(gains: dict[str, int], state: RunState, cfg: dict) -> float:
    """Weighted value of a set of stat gains: each gain integrated along the taper."""
    m = stat_model(state, cfg)
    return sum(m.value(s, g) for s, g in gains.items() if s in STAT_CAPS and g)


def sp_weight(state: RunState, cfg: dict) -> float:
    """Value of 1 SP: weights.skill_pts, lowered (not below targets.sp_floor) once the
    projected SP passes the run's SP budget."""
    return _sec(cfg, "weights")["skill_pts"] * stat_model(state, cfg).sp_mult


def energy_price(state: RunState, cfg: dict) -> float:
    w = _sec(cfg, "weights")
    p = w["energy"]
    if state.energy < w["energy_low"]:
        p *= w["energy_low_mult"]
    tus = cal.turns_until_summer(state.turn)
    if tus is not None and 0 < tus <= 4:
        p *= w["energy_pre_summer_mult"]
    return p


def mood_step_value(state: RunState, cfg: dict) -> float:
    """Value of one mood step now. Each step moves training stat gains by `step_mult`
    (Great +20%, Good +10%, Normal 0, Bad -10%, Awful -20%) for about `horizon` turns
    (until an event or a failed training takes it back), of which `train_share` are trainings.

    The per-turn base is the mean value of this turn's two best trainings, with this turn's
    mood taken out (the packet's previews already include it).
    """
    m = _sec(cfg, "mood")
    vals = sorted((gains_value(c.gains, state, cfg) for c in state.commands
                   if c.kind == "train" and c.enabled and c.gains), reverse=True)[:2]
    base = sum(vals) / len(vals) if vals else m["fallback_turn_value"]
    base /= max(1.0 + m["step_mult"] * (state.mood - 3), 0.5)
    turns = min(m["horizon"], max(cal.LAST_TURN - state.turn, 0))
    return base * m["step_mult"] * turns * m["train_share"]


def mood_change_value(delta: int, state: RunState, cfg: dict) -> float:
    """Value of a mood change of `delta` steps, clamped to the 1..5 scale."""
    new = min(max(state.mood + delta, 1), 5)
    return (new - state.mood) * mood_step_value(state, cfg)


def skill_relevance(tags, state: RunState, cfg: dict) -> float:
    """1 for a skill that works at the run's style / distance (or a general one), else
    `hints.irrelevant_mult` (zero by default)."""
    goal = stat_model(state, cfg).targets.goal or run_goal(state, cfg)   # the run's picked goal first
    return goal.hint_relevance(tags, _c(cfg, "hints", "irrelevant_mult"))


def hint_share(sup: SupportOnFacility, state: RunState, cfg: dict) -> float:
    """Expected relevance of a support card's hint: the share of the skills it can hint that
    suit this run (1 when the card's hint skills are unknown)."""
    if not sup.hint_skills:
        return 1.0
    return sum(skill_relevance(t, state, cfg) for t in sup.hint_skills) / len(sup.hint_skills)


# Skill cost discount by hint level: 10% per level for 1-3, 5% for 4 and 5 (additive).
HINT_DISCOUNT = (0.0, 0.10, 0.20, 0.30, 0.35, 0.40)
MAX_HINT_LEVEL = 5


def skill_hint_value(sid: int, tags, levels: int, state: RunState, cfg: dict) -> float:
    """Value of `levels` hint levels on skill `sid`: the SP its cost drops by (from the level
    it has now, capped at 5), plus `hints.unlock` for the first hint of a skill (a skill that
    isn't innate can only be bought once hinted); both x its style / distance relevance."""
    h = _sec(cfg, "hints")
    now = min(state.skill_hints.get(sid, 0), MAX_HINT_LEVEL)
    new = min(now + max(levels, 1), MAX_HINT_LEVEL)
    cost = (h.get("costs") or {}).get(sid) or default_master_cost(sid) or h["default_cost"]
    saved = cost * (HINT_DISCOUNT[new] - HINT_DISCOUNT[now])
    v = saved * sp_weight(state, cfg) * h["sp_mult"] + (h["unlock"] if now == 0 else 0.0)
    return skill_relevance(tags, state, cfg) * v


def default_master_cost(sid: int) -> int | None:
    from gm.parse import default_master       # lazy: the parser imports this module's helpers
    return default_master().skill_cost.get(sid)


def hint_value(sup: SupportOnFacility, state: RunState, cfg: dict) -> tuple[float, float]:
    """Expected value of one hint from this card, and the expected relevance (for the reason).

    A hint picks one of the card's hint groups: a skill it can still hint (not learned, below
    level 5) or the card's stat hint (e.g. Ramonu Wit: Wit +6, SP +5); a card with no skill
    left (or none at all) always gives the stats. A skill hint gives 1 + the card's Hint Lv Up
    levels. Without master.mdb data: `weights.hint` x the share of relevant hint skills."""
    if not sup.hint_pool and not sup.hint_stats:
        share = hint_share(sup, state, cfg)
        return _sec(cfg, "weights")["hint"] * share, share
    pool = [(sid, t) for sid, t in sup.hint_pool
            if sid not in state.learned_skills and state.skill_hints.get(sid, 0) < MAX_HINT_LEVEL]
    groups = len(pool) + (1 if sup.hint_stats else 0)
    if not groups:
        return 0.0, 1.0
    stats = {k: v for k, v in sup.hint_stats.items() if k != "sp"}
    v = gains_value(stats, state, cfg) + sup.hint_stats.get("sp", 0) * sp_weight(state, cfg) if sup.hint_stats else 0.0
    v += sum(skill_hint_value(sid, t, sup.hint_levels, state, cfg) for sid, t in pool)
    rel = (sum(skill_relevance(t, state, cfg) for _, t in pool) / len(pool)) if pool else 1.0
    return v / groups, rel


def bond_value(bond: int, gain: float, state: RunState, cfg: dict, card_type: str = "",
               ancestors: bool = False) -> float:
    """Value of `gain` bond points for a card at `bond`.

    A card that can rainbow is worth what the points bring its rainbow forward: it needs
    (80 - bond) / `bond.per_training` more trainings with it, one every `turns_per_training`
    turns, and every turn of rainbow before the run ends is worth `rainbow_turn_value`. So a
    point counts the same far from or close to 80, as long as the rainbow still comes before
    the end; points past 80 count nothing. Progenitors (outing chain at 60, Pure Passion at 80)
    and other cards that never rainbow keep the flat per-point value fading by
    `weights.bond_decay_turn`."""
    b, w = _sec(cfg, "bond"), _sec(cfg, "weights")
    top = b["rainbow_at"]
    pts = max(0.0, min(bond + gain, top) - bond)
    if pts <= 0:
        return 0.0
    if ancestors or card_type in NON_RAINBOW_TYPES:
        decay = max(0.0, 1.0 - state.turn / w["bond_decay_turn"])
        mult = w["ancestors_bond_mult"] if ancestors else 1.0
        return pts / b["per_training"] * w["bond_per_card"] * mult * decay
    left = max(cal.LAST_TURN - state.turn, 0)
    per_point = b["turns_per_training"] / b["per_training"]

    def rainbow_turns(x: float) -> float:
        return max(0.0, left - (top - x) * per_point)
    return b["rainbow_turn_value"] * (rainbow_turns(bond + pts) - rainbow_turns(bond))


def click_bond(sup: SupportOnFacility, supports: list[SupportOnFacility], cfg: dict, blue: bool = False) -> float:
    """Bond a card expects from one click: the training's own, plus its hint's: on a normal
    click only one of the cards showing a hint icon hints (captures: +5 for the one that fires),
    on a Blue pop every card does."""
    b = _sec(cfg, "bond")
    if blue:
        return b["per_training"] + b["hint"]
    icons = sum(1 for s in supports if s.has_hint)
    return b["per_training"] + (b["hint"] / icons if sup.has_hint and icons else 0.0)


def supports_bond_value(supports: list[SupportOnFacility], state: RunState, cfg: dict, blue: bool = False) -> float:
    return sum(bond_value(s.bond, click_bond(s, supports, cfg, blue), state, cfg, s.card_type, s.is_ancestors)
               for s in supports if not s.is_friendship)


def click_hint_value(supports: list[SupportOnFacility], state: RunState, cfg: dict) -> float:
    """Expected hint value of one click: when several cards show a hint icon, only one of
    them gives its hint, picked at random (in the captures a click with 2-3 icons never raised
    two skill hints). NPC partners (Director, Journalist) and the goddesses never hint; the
    parser already leaves them out of `supports`."""
    hinting = [s for s in supports if s.has_hint]
    if not hinting:
        return 0.0
    return sum(hint_value(s, state, cfg)[0] for s in hinting) / len(hinting)


def nominal_mood(cmd: Command, cfg: dict) -> int:
    """Mood steps an action gives (outings); trainings and races give none."""
    if cmd.kind != "outing":
        return 0
    nm = _sec(cfg, "mood")["nominal"]
    key = "summer_outing" if "summer" in cmd.note else cmd.id
    return int(nm.get(key, nm.get("outing", 1)))


def nominal_energy(cmd: Command, cfg: dict) -> int:
    """Energy of an action. Trainings carry the packet's preview; the rest use config values."""
    if cmd.kind == "train":
        return cmd.energy
    ne = cfg.get("nominal_energy") or {}
    if cmd.kind == "race":
        key = "objective_race" if cmd.objective else "race"
    elif cmd.kind == "outing":
        key = "summer_outing" if "summer" in cmd.note else cmd.id
    else:
        key = cmd.id
    return int(ne.get(key, cmd.energy))


def stat_share(stat: str, state: RunState) -> float:
    """Rough chance that a turn's training yields this stat (so a flat +1 applies)."""
    trains = [c for c in state.commands if c.kind == "train" and c.enabled]
    if not trains:
        return 0.4
    return sum(1 for c in trains if c.gains.get(stat, 0) > 0) / len(trains)


def type_unit_value(t: FragType, state: RunState, cfg: dict) -> float:
    """Value of +1 flat bonus of this type for one turn."""
    if t == FragType.SP:
        return sp_weight(state, cfg)
    stat = TYPE_TO_STAT[t]
    return stat_share(stat, state) * stat_weight(stat, state, cfg)


def future_mix(cfg: dict) -> dict[Color, float]:
    return {Color(k): v for k, v in _sec(cfg, "fragments")["future_mix"].items()}


def new_rainbows(supports: list[SupportOnFacility]) -> int:
    """Cards a Yellow burst would newly turn into friendship training."""
    return sum(1 for s in supports if not s.is_friendship and s.card_type not in NON_RAINBOW_TYPES)


def blue_sp(supports: list[SupportOnFacility], board_sp_bonus: int) -> int:
    """VF: 20 SP per head, 25 for Wit cards, plus the board's SP-shard bonus once.

    `supports` holds support cards only; the parser leaves NPC partners (ids >= 101)
    out, and the capture shows they get no Blue hint and no SP (see module docstring).
    """
    if not supports:
        return 0
    return sum(25 if s.card_type == "wit" else 20 for s in supports) + board_sp_bonus


def wisdom_colour(state: RunState, cfg: dict | None = None,
                  target: Color | None = None) -> tuple[Color | None, float]:
    """Colour of a formed Wisdom and how sure we are. The packet's node 15 wins."""
    if state.wisdom_color is not None:
        return state.wisdom_color, 1.0
    if len(state.tree) < TREE_SIZE:
        return None, 0.0
    probs = wisdom_color_from_full(state.tree_colors)
    best = max(probs.values())
    tied = [c for c, p in probs.items() if p == best]
    c = target if target in tied else tied[0]
    return c, best


# ---------------------------------------------------------------- Wisdom value

def training_turns_left(turn: int) -> int:
    """Turns after this one that can still benefit from a permanent training bonus."""
    return max(cal.LAST_TURN - 1 - turn, 0)


def wisdom_level_value(state: RunState, color: Color, cfg: dict, turn: int | None = None,
                       ) -> tuple[float, list[str]]:
    """Value of one more Insight Level of `color` gained on `turn` (default: now)."""
    wv = cfg.get("wisdom") or {}
    turn = state.turn if turn is None else turn
    lv = state.goddess_levels.get(color, 0)
    if lv >= MAX_LEVEL:
        return 0.0, [f"{color.value} already level {MAX_LEVEL}"]
    new = lv + 1
    left = training_turns_left(turn)
    reasons = []
    bonus = TRAINING_BONUS_PCT[new] - TRAINING_BONUS_PCT[lv]
    v = left * wv.get("train_frac", 0.75) * wv.get("typical_training", 50) * bonus / 100
    eff = LEVEL_EFFECT_PCT[color][new] - LEVEL_EFFECT_PCT[color][lv]
    v += left * (wv.get("effect_per_pct") or {}).get(color.value, 0.04) * eff
    th = wv.get("thresholds") or {}
    for ye in YEAR_END_TURNS:
        y = ye // cal.TURNS_PER_YEAR
        if turn <= ye and new == y:
            gate = th.get("year_end_gate", 0)
            gate = gate.get(ye, gate.get(str(ye), 0)) if isinstance(gate, dict) else gate
            if gate:
                v += gate
                reasons.append(f"{color.value} {new} for the year-end race on {ye}")
            break
    if turn <= LEVEL_EVENT_TURN and new in (4, 5) and \
            all(state.goddess_levels.get(c, 0) < new for c in Color if c != color):
        v += th.get(f"level{new}", 0)
        reasons.append(f"first goddess at {new}")
    levels = {**state.goddess_levels, color: new}
    if sum(levels.values()) == 12 and sum(state.goddess_levels.values()) < 12:
        v += th.get("sum12", 0)
        reasons.append("levels reach 12")
    if min(levels.values()) >= 3 > min(state.goddess_levels.values()):
        v += th.get("all3", 0)
        reasons.append("all three at 3+")
    return v, reasons


def expected_wisdom_value(state: RunState, cfg: dict, probs: dict[Color, float],
                          fill_turn: int | None = None) -> float:
    """Expected value of the tree being filled, over the colour probabilities."""
    fv = _sec(cfg, "fragments")
    t = fill_turn or state.turn
    v = sum(p * wisdom_level_value(state, c, cfg, t)[0] for c, p in probs.items() if p > 0)
    v += fv.get("wisdom_active_value", 30)        # the one-turn effect, whatever the colour
    return max(v, fv.get("wisdom_value_floor", 0))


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

def colour_values(state: RunState, cfg: dict, target: Color | None, p: pacing.Pace,
                  fill_turn: int) -> dict[Color, float]:
    """What each Wisdom colour is worth for the tree being built (scorer v2).

    Level value of that colour on the fill turn (0 for a goddess at level 5, thresholds
    included), + `colour_premium` for the plan target, + the Red race bonus when this is
    a reachable Red anchor tree. Fragments then earn sum(dP(colour) * value). It replaces
    v1's flat `colour_premium x red_anchor_mult`, which kept chasing Red at level 5.
    """
    fc = _sec(cfg, "fragments")
    vals = {c: wisdom_level_value(state, c, cfg, fill_turn)[0] for c in Color}
    if target is not None and state.goddess_levels.get(target, 0) < MAX_LEVEL:
        vals[target] += fc["colour_premium"]
    if p.red_tree:
        vals[Color.RED] += red_race_bonus(cfg, state, p.deadline if pacing.rae_enabled(cfg)
                                          else next_anchor(state.turn, cfg))
    return vals


def fragment_value(cmd: Command, state: RunState, cfg: dict, target: Color | None,
                   press: float, wisdom_v: float | None = None,
                   colour_values: dict[Color, float] | None = None) -> tuple[float, list[str]]:
    if not cmd.fragment or state.wisdom_ready or state.absorbed_this_turn:
        return 0.0, []          # a full tree takes nothing; after an absorb nothing drops until next turn
    fc = _sec(cfg, "fragments")
    wisdom_v = fc["wisdom_value"] if wisdom_v is None else wisdom_v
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
        v += press * wisdom_v / TREE_SIZE
        if colour_decides_slot(slot):
            reasons.append(f"fills slot {slot + 1} (colour anchor)")
        tree.append(new)
        total += v
    if target is not None or colour_values:
        mix = future_mix(cfg)
        p0 = wisdom_color_probs(colors_before, mix)
        p1 = wisdom_color_probs([f.color for f in tree], mix)
        if colour_values is None:       # v1 behaviour: a flat premium on the target colour
            premium = fc["colour_premium"] * (fc["red_anchor_mult"] if target == Color.RED else 1.0)
            colour_values = {target: premium}
        total += sum((p1.get(c, 0.0) - p0.get(c, 0.0)) * v for c, v in colour_values.items())
        if target is not None and abs(p1.get(target, 0) - p0.get(target, 0)) >= 0.1:
            reasons.append(f"P({target.value}) {p0.get(target, 0):.0%}→{p1.get(target, 0):.0%}")
    if n == 2:
        reasons.append("x2 shards")
    # A failed training leaves the tree unchanged, including both colour anchors.
    if cmd.kind == "train" and cmd.fail_rate:
        if cmd.fail_rate >= 1:
            return 0.0, ["no fragments on failure"]
        total *= 1 - cmd.fail_rate
        reasons = [f"on success: {reason}" for reason in reasons]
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


# ---------------------------------------------------------------- races / facilities

def fan_goal(turn: int, cfg: dict) -> float:
    """Fan count the run should have by `turn` (piecewise linear between config points)."""
    pts = sorted((int(k), float(v)) for k, v in (_c(cfg, "races", "fan_goal", {}) or {}).items())
    if not pts:
        return 0.0
    prev_t, prev_v = 0, 0.0
    for t, v in pts:
        if turn <= t:
            return prev_v + (v - prev_v) * (turn - prev_t) / max(t - prev_t, 1)
        prev_t, prev_v = t, v
    return pts[-1][1]


# Grandmasters unique skill checks occur in Senior early February, early April
# and late December. Dirt thresholds follow the trainee, not the chosen surface.
# https://uma.guide/guides/grand-masters
DIRT_FAN_TRAINEES = {1043, 1046, 1052, 1098, 1099, 1100}


def fan_shortfall(state: RunState, cfg: dict) -> float:
    """Discretionary TT pacing only. Career deadlines use goal_objective_values."""
    goal = stat_model(state, cfg).targets.goal or run_goal(state, cfg)
    if goal.kind != "tt":
        return 0.0
    dirt = state.chara_id in DIRT_FAN_TRAINEES
    for check, turf_goal, dirt_goal in ((51, 60000, 40000), (55, 70000, 60000), (72, 120000, 80000)):
        if state.turn < check:
            target = min(fan_goal(state.turn, cfg), dirt_goal if dirt else turf_goal)
            return max(0.0, target - state.fans)
    return 0.0


def race_streak(state: RunState) -> int:
    """Races on the turns right before this one (the run's year-end races included)."""
    raced = set(state.race_turns) | {t for t in YEAR_END_TURNS if t < state.turn}
    n, t = 0, state.turn - 1
    while t in raced:
        n, t = n + 1, t - 1
    return n


def consecutive_race_penalty(state: RunState, cfg: dict) -> tuple[float, str]:
    """Expected cost of the penalties an optional race now makes possible: it is race number
    streak+1 in a row, and the forced race next turn (objective / year-end) one more. From the
    3rd in a row on, each race risks mood -1, a stat loss and a bad condition (`races.consecutive`
    in config.yaml: estimates, the captures hold a single 3-race streak with no penalty)."""
    c = (cfg.get("races") or {}).get("consecutive") or {}
    chance = {int(k): v for k, v in (c.get("chance") or {3: 0.3, 4: 0.5}).items()}
    if not chance:
        return 0.0, ""
    first = min(chance)
    n = race_streak(state) + 1
    nth = [n]
    if state.objective_race_next_turn or (state.turn + 1) in YEAR_END_TURNS:
        nth.append(n + 1)
    top = max(chance)
    p = sum(chance[top] if k > top else chance.get(k, 0.0) for k in nth if k >= first)
    if not p:
        return 0.0, ""
    avg_w = sum(stat_weight(s, state, cfg) for s in STAT_CAPS) / len(STAT_CAPS)
    hit = (-mood_change_value(c.get("mood", -1), state, cfg)
           + c.get("stat_loss", 10) * avg_w
           + c.get("bad_condition_chance", 0.25) * -_c(cfg, "events", "status_bad", -40))
    which = " and ".join(f"{k}{'rd' if k == 3 else 'th'}" for k in nth if k >= first)
    return p * hit, f"{which} race in a row: risk of mood, stat and bad-condition penalties"


HEAL_NOTE = {4: "training gives 0 Speed", 6: "more training failures"}


def heal_value(state: RunState, cfg: dict) -> tuple[float, list[str]]:
    """The infirmary heals the trainee's bad conditions: each is worth `events.heal[id]`, else
    -`events.status_bad` (the same price an event pays for giving one)."""
    from .events import BAD_CONDITIONS
    bad = sorted(set(state.conditions) & BAD_CONDITIONS)
    if not bad:
        return 0.0, []
    ec = cfg.get("events") or {}
    heal = {int(k): float(v) for k, v in (ec.get("heal") or {4: 90, 6: 12}).items()}
    base = -float(ec.get("status_bad", -40))
    from .parse import default_master
    names = default_master().condition_names
    v = sum(heal.get(c, base) for c in bad)
    why = ", ".join(names.get(c, f"#{c}") + (f" ({HEAL_NOTE[c]})" if c in HEAL_NOTE else "") for c in bad)
    return v, [f"heals {why}"]


def race_reward_value(state: RunState, cfg: dict, grade: int | None = None,
                      turn: int | None = None) -> tuple[float, float, float]:
    """(value, stats, SP) of a won race's rewards plus the fixed events after it (measured in
    the recorded runs, x the deck's Race Bonus): a year-end race by `turn`, else by `grade`.
    The stats are spread evenly over the five."""
    from .targets import race_gains
    st, sp = race_gains(state, cfg, grade=grade, turn=turn)
    v = gains_value({s: st / len(STAT_CAPS) for s in STAT_CAPS}, state, cfg) + sp * sp_weight(state, cfg)
    return v, st, sp


def race_value(cmd: Command, state: RunState, cfg: dict) -> tuple[dict[str, float], list[str]]:
    w = _sec(cfg, "weights")
    rc = cfg.get("races") or {}
    bd, reasons = {}, []
    rb = f" (Race Bonus {state.race_bonus}%)" if state.race_bonus is not None else ""
    by_grade = rc.get("rewards_by_grade", True)
    if cmd.objective and not by_grade:
        mult = race_bonus_mult(state)
        scale = mult / (1 + rc.get("reference_race_bonus", 25) / 100) if mult else 1.0
        bd["race"] = rc.get("objective", w["race_base"]) * scale
        reasons.append("objective race")
        return bd, reasons
    if cmd.objective:
        from .targets import objective_grade
        if state.turn in YEAR_END_TURNS or state.turn == cal.GM_TURN:
            v, st, sp = race_reward_value(state, cfg, turn=state.turn)
        else:
            v, st, sp = race_reward_value(state, cfg, grade=objective_grade(state.objective_programs.get(state.turn)))
        bd["race"] = v
        reasons.append(f"objective race: ≈+{st:.0f} stats, +{sp:.0f} SP with the events after it{rb}")
        return bd, reasons
    from .racelist import rank_races
    try:
        best = next(iter(rank_races(state, cfg)), None)
    except Exception:          # noqa: BLE001  (no master.mdb)
        best = None
    if best is not None and best.grade_id and by_grade:
        v, st, sp = race_reward_value(state, cfg, grade=best.grade_id)
        bd["race"] = v * best.fit
        reasons.append(f"{best.grade} {best.name}: ≈+{st * best.fit:.0f} stats, +{sp * best.fit:.0f} SP{rb}")
    else:
        mult = race_bonus_mult(state)
        scale = mult / (1 + rc.get("reference_race_bonus", 25) / 100) if mult else 1.0
        bd["race"] = w["race_base"] * scale
        if state.race_bonus is not None:
            reasons.append(f"Race Bonus {state.race_bonus}%")
    pen, why = consecutive_race_penalty(state, cfg)
    if pen:
        bd["race_streak"] = -pen
        reasons.append(why)
    if best is not None:
        if not by_grade:
            reasons.append(f"{best.grade} {best.name}")
        bd.update(best.bonuses)
        reasons.extend(best.reasons)
        return bd, reasons
    # No course data to rank. Keep the existing generic action estimates.
    from . import characters as ch
    sv, sr = ch.race_secret_value(cmd, state, cfg)
    if sv:
        bd["secret"] = sv
        reasons += sr
    gv, gr = goal_objective_value(state, cfg)
    if gv:
        bd["objective_goal"] = gv
        reasons += gr
    short = fan_shortfall(state, cfg)
    if short > 0:
        p = (rc.get("entry") or {}).get("win_prob", racelist.DEFAULT_ENTRY["win_prob"])
        expected, _ = racelist.expected_fans(state, {}, rc.get("fans_per_race", 0), p)
        gain = min(expected, short)
        bd["fans"] = gain / 1000 * rc.get("fan_value_per_1000", 0)
        reasons.append(f"{short:,.0f} fans behind TT unique skill pace")
    return bd, reasons


GRADE_NAMES = {100: "G1", 200: "G2", 300: "G3", 400: "OP", 700: "Pre-OP", 800: "Maiden", 900: "Debut"}


def goal_progress(goal: dict, state: RunState) -> int:
    """Races so far that count toward a race-result objective: finished `place` or better in a
    career race of its grade or better, after the objective before it."""
    from .parse import default_master          # lazy: parse imports this module's helpers
    m = default_master()
    done = 0
    for turn, program, rank in state.race_results:
        info = m.career_program(program)
        if (goal["since"] < turn <= goal["turn"] and info and 0 < info[3] <= goal["grade"]
                and rank and rank <= goal["place"]):
            done += 1
    return done


def goal_objective_values(state: RunState, cfg: dict) -> dict[int, tuple[float, list[str]]]:
    """Value each program separately, sharing the future schedule across today's entries."""
    from .parse import default_master
    from .raceplan import goal_chances
    rc = cfg.get("races") or {}
    g = {"enabled": True, "miss_value": 600, "place_prob": 0.85, "fans_prob": 0.9,
         **(rc.get("goal_objectives") or {})}
    if not g["enabled"] or not state.run_goals:
        return {}
    m = default_master()
    calendar = m.career_calendar()
    programs = state.races_on_offer or calendar.get(state.turn) or [0]
    values = {}
    for goal in state.run_goals:
        if state.turn > goal["turn"]:
            continue
        if goal["kind"] == "fans":
            need = goal["fans"] - state.fans
            label = f"{goal['fans']:,} fans ({need:,} short)"
        else:
            if state.turn <= goal["since"]:
                continue
            done = goal_progress(goal, state)
            need = goal["count"] - done
            grade = GRADE_NAMES.get(goal["grade"], f"grade {goal['grade']}")
            label = f"top {goal['place']} in {goal['count']} {grade} races ({done}/{goal['count']} done)"
        if need <= 0:
            continue
        chances = goal_chances(state, m, calendar, programs, goal, need, g, rc.get("fans_per_race", 6000))
        for pid, delta in chances.items():
            value = g["miss_value"] * delta
            if value < 0.5:
                continue
            total, why = values.get(pid, (0.0, []))
            info = m.career_program(pid)
            setup = goal["kind"] == "results" and info and info[3] > goal["grade"]
            reason = "build fans for entry" if setup else "objective"
            why.append(f"{reason}: {label} by {cal.label(goal['turn'])}")
            values[pid] = total + value, why
    return values


def goal_objective_value(state: RunState, cfg: dict) -> tuple[float, list[str]]:
    return max(goal_objective_values(state, cfg).values(), key=lambda item: item[0], default=(0.0, []))


def facility_value(cmd: Command, state: RunState, cfg: dict) -> float:
    """Progress toward the next facility level (trainings below Lv5, not summer camp)."""
    fc = cfg.get("facility") or {}
    if cmd.kind != "train" or not cmd.level or cmd.level >= MAX_LEVEL or cal.is_summer(state.turn):
        return 0.0
    per_point = fc.get("level_value", 0) / max(fc.get("level_points", 12), 1)
    return fc.get("points_per_training", 4) * per_point * training_turns_left(state.turn) / cal.LAST_TURN


# ---------------------------------------------------------------- per command

def outing_turns_left(state: RunState, finish_by: int) -> int:
    """Turns from now to `finish_by` on which a goddess outing can be taken: not summer camp
    (the summer outing replaces it), not a year-end race turn, not an objective race turn."""
    blocked = cal.SUMMER_TURNS | set(YEAR_END_TURNS) | set(state.objective_turns)
    return sum(1 for t in range(state.turn, finish_by + 1) if t not in blocked)


def outing_chain_value(cmd: Command, state: RunState, cfg: dict) -> tuple[float, list[str]]:
    """Finish all five Progenitors goddess outings by the end of the run (the player's goal).

    Worth `must_value` x (share of the remaining usable turns that still have to be
    outings) ^ `ramp_power`: next to nothing early (energy and the expected gains decide),
    rising as the turns run out, and the full `must_value` once every usable turn is needed."""
    g = _sec(cfg, "goddess_outings")
    if cmd.id != "outing:goddess" or state.goddess_outings_done is None:
        return 0.0, []
    total = g.get("total", 5)
    left = total - state.goddess_outings_done
    if left <= 0:
        return 0.0, []
    slots = outing_turns_left(state, g.get("finish_by", cal.LAST_TURN - 1))
    share = 1.0 if slots <= left else (left / slots) ** g.get("ramp_power", 1.0)
    pick = f", pick {state.goddess_outing_pick.value}" if state.goddess_outing_pick else ""
    why = f"goddess outing {state.goddess_outings_done + 1}/{total}{pick}: {left} left, {slots} usable turns"
    return g.get("must_value", 150) * share, [why + (" (must go now)" if slots <= left else "")]


def score_command(cmd: Command, state: RunState, cfg: dict, target: Color | None,
                  press: float, wisdom_v: float | None = None,
                  cvals: dict[Color, float] | None = None, *, absorb_blue: bool = False) -> Recommendation:
    w = _sec(cfg, "weights")
    bd: dict[str, float] = {}
    reasons: list[str] = []

    ok = 1.0 - cmd.fail_rate
    spw = sp_weight(state, cfg)
    bd["stats"] = ok * gains_value(cmd.gains, state, cfg)
    bd["skill_pts"] = ok * cmd.sp * spw
    nominal = (cfg.get("nominal_gains") or {}).get(cmd.id) if cmd.kind != "train" else None
    date = None
    if cmd.id == "outing:goddess":
        from . import dates
        date = dates.best_date(state, cfg)
        if date:                 # the date's own rewards (data/goddess_dates.json) replace the nominal ones
            nominal = None
            bd["date"] = date[1]
            reasons.append(f"{dates.label(date[0])}: ≈{date[1]:.0f} in stats / SP / hints")
    if nominal:          # expected stats/SP of an action the packet doesn't preview
        avg_w = sum(stat_weight(s, state, cfg) for s in STAT_CAPS) / len(STAT_CAPS)
        bd["stats"] += nominal.get("stats", 0) * avg_w
        bd["skill_pts"] += nominal.get("sp", 0) * spw
        reasons.append(f"≈+{nominal.get('stats', 0)} stats, +{nominal.get('sp', 0)} SP expected")
    chain, chain_r = outing_chain_value(cmd, state, cfg)
    if chain:
        bd["outings"] = chain
        reasons += chain_r
    blue_training = (cmd.kind == "train" and blue.enabled(cfg)
                     and (absorb_blue or state.activated_wisdom == Color.BLUE))
    hinting = [s for s in cmd.supports if s.has_hint]
    if blue_training:
        parts, notes = blue.rewards(cmd, state, cfg)
        bd.update(parts)
        reasons += notes
    elif hinting:
        rel = [hint_value(s, state, cfg)[1] for s in hinting]
        bd["hints"] = ok * click_hint_value(cmd.supports, state, cfg)
        if any(r < 0.5 for r in rel):
            reasons.append("hint mostly off-style / off-distance")
    else:
        bd["hints"] = 0.0

    if not blue_training:
        bd["bond"] = ok * supports_bond_value(cmd.supports, state, cfg) if cmd.kind == "train" else 0.0
    friends = sum(1 for s in cmd.supports if s.is_friendship)
    if friends:
        reasons.append(f"{friends} rainbow")

    price = energy_price(state, cfg)
    energy = date[2].get("energy", nominal_energy(cmd, cfg)) if date else nominal_energy(cmd, cfg)
    if energy < 0:
        bd["energy"] = energy * price
    elif energy > 0:
        usable = min(energy, max(state.max_energy - state.energy, 0))
        bd["energy"] = usable * price
        if usable < energy * 0.5:
            reasons.append("energy would overflow")

    mood_up = nominal_mood(cmd, cfg)
    if mood_up:
        mv = mood_change_value(mood_up, state, cfg)
        if mv:
            bd["mood"] = mv
            reasons.append(f"mood +{min(mood_up, 5 - state.mood)} (training gains +{10 * min(mood_up, 5 - state.mood)}%)")

    if cmd.fail_rate > 0:
        # A failed training also costs a mood step (priced like any other mood step).
        bd["fail_risk"] = cmd.fail_rate * (mood_change_value(-1, state, cfg) - w["fail_mood_penalty"])
        if cmd.fail_rate >= 0.1:
            reasons.append(f"{cmd.fail_rate:.0%} fail")

    if cmd.kind == "race":
        rbd, rr = race_value(cmd, state, cfg)
        bd.update(rbd)
        reasons += rr

    if cmd.kind == "infirmary" or (cmd.kind == "race" and cmd.objective):
        from . import characters as ch
        sv, sr = (ch.race_secret_value if cmd.kind == "race" else ch.infirmary_secret_value)(cmd, state, cfg)
        if sv:
            bd["secret"] = sv
            reasons += sr

    if cmd.kind == "infirmary":
        hv, hr = heal_value(state, cfg)
        if hv:
            bd["heal"] = hv
            reasons += hr

    fac = facility_value(cmd, state, cfg)
    if fac:
        bd["facility"] = ok * fac

    fv, fr = fragment_value(cmd, state, cfg, target, press, wisdom_v, cvals)
    bd["fragments"] = fv
    reasons += fr

    anc = next((s for s in cmd.supports if s.is_ancestors), None)
    if anc and cmd.kind == "train" and not state.wisdom_ready and not state.absorbed_this_turn:
        awarded = fragments_awarded(len(state.tree), cmd.fragment.count if cmd.fragment else 0)
        slot = len(state.tree) + awarded
        if slot < TREE_SIZE:
            wv = _sec(cfg, "fragments")["wisdom_value"] if wisdom_v is None else wisdom_v
            # During Pure Passion the shard picker (Change of Pace) comes every time: in the
            # captures it showed after every Pure Passion training with the card.
            passion = PURE_PASSION in state.conditions
            p_extra = 1.0 if passion else _c(cfg, "fragments", "ancestors_extra_prob", 0.5)
            bd["ancestors"] = ok * p_extra * (press * wv / TREE_SIZE
                                              + _sec(cfg, "fragments")["colour_premium"] * 0.15)
            c, _ = ancestors_pick(state, slot, target)
            if ok:
                condition = "on success: " if cmd.fail_rate else ""
                reasons.append(f"{condition}Progenitors {'sure' if passion else f'{p_extra:.0%}'} extra shard"
                               f"{' (Pure Passion)' if passion else ''}: pick {c.value}")
    if anc and cmd.kind == "train" and not blue_training and PURE_PASSION not in state.conditions:
        p, v = pure_passion_chance(anc.bond, cfg), pure_passion_value(state, cfg)
        if ok * p * v:
            bd["pure_passion"] = ok * p * v
            n = pure_passion_turns(state, cfg)
            reasons.append(f"{ok * p:.0%} chance of Pure Passion (up to {n} more training turn{'s' if n != 1 else ''})")

    return Recommendation(cmd, round(sum(bd.values()), 1), {k: round(v, 1) for k, v in bd.items()}, reasons,
                          energy=energy)


# ---------------------------------------------------------------- absorb composites

PURE_PASSION = 102     # condition: Pure Passion: Progenitors and Guides (the card gives friendship training)


def pure_passion_chance(bond: int, cfg: dict) -> float:
    """Chance a training with the Progenitors card starts Pure Passion while it is off. In the
    captures: 44/95 at bond 80+, 2/16 at 60-79, 0/66 below 60."""
    pc = _sec(cfg, "pure_passion")
    return next((float(p) for b, p in sorted(((int(k), v) for k, v in pc["chance"].items()), reverse=True)
                 if bond >= b), 0.0)


def pure_passion_turns(state: RunState, cfg: dict) -> int:
    """Only future training boards within the effect window can use a new activation."""
    duration = int(_sec(cfg, "pure_passion")["turns"])
    left = min(duration, training_turns_left(state.turn))
    return sum(t not in state.objective_turns for t in range(state.turn + 1, state.turn + left + 1))


def pure_passion_value(state: RunState, cfg: dict, base: float | None = None) -> float:
    pc = _sec(cfg, "pure_passion")
    value = float(pc["value"] if base is None else base)
    return value * pure_passion_turns(state, cfg) / max(pc["turns"], 1)


def next_anchor(turn: int, cfg: dict, after: bool = False) -> int | None:
    anchors = ((cal.JUNIOR_RED_ANCHOR,) if _c(cfg, "pacing", "junior_red") else ()) + cal.RED_ANCHORS
    return next((a for a in anchors if (a > turn if after else a >= turn)), None)


# Grand Masters year-end races, win rewards before Race Bonus (GameTora's scenario guide,
# matched by the recorded runs): all five stats +n and SP; Darley (Red) adds SP and Byerley
# (Yellow) one random +10 stat per year when that goddess's level >= the year (GM race: none).
YEAR_END_REWARDS = {24: (1, 10, 50), 48: (2, 15, 60), 72: (3, 20, 70), 78: (0, 20, 80)}
DARLEY_SP = {1: 20, 2: 30, 3: 45}


def race_bonus_mult(state: RunState | None) -> float | None:
    """1 + the deck's Race Bonus, or None when unknown (no master.mdb)."""
    if state is None or state.race_bonus is None:
        return None
    return 1.0 + state.race_bonus / 100.0


def year_end_reward_value(turn: int, state: RunState, cfg: dict, red_level_bonus: int = 0) -> float:
    """Value of the year-end race rewards on `turn` before Race Bonus (win assumed)."""
    year, stats, sp = YEAR_END_REWARDS[turn]
    if year:
        lv = state.goddess_levels
        if lv.get(Color.RED, 0) + red_level_bonus >= year:
            sp += DARLEY_SP[year]
        extra = 10 * year if lv.get(Color.YELLOW, 0) >= year else 0
    else:
        extra = 0
    avg_w = sum(stat_weight(s, state, cfg) for s in STAT_CAPS) / len(STAT_CAPS)
    return (5 * stats + extra) * avg_w + sp * sp_weight(state, cfg)


def red_race_bonus(cfg: dict, state: RunState | None = None, turn: int | None = None) -> float:
    """Value of Red's +35% on the year-end race of `turn` (an anchor). With the deck's Race
    Bonus known: 0.35 x (1 + Race Bonus) x the race's rewards (the captures show the two
    multiply: run 2 WBC 15 -> 24 = 15 x 1.2 x 1.35). Otherwise the flat `absorb.red_race_bonus`."""
    flat = _c(cfg, "absorb", "red_race_bonus", 70)
    mult = race_bonus_mult(state)
    turn = state.turn if turn is None and state is not None else turn
    if mult is None or turn not in YEAR_END_REWARDS:
        return flat
    # Never below the flat value (scaled by Race Bonus vs the reference deck): late in the run
    # most stats sit past their targets, the computed value fell to ~40 on turn 78 and Red got
    # popped on 77 for its energy, losing the GM race's +35% (the tuned behaviour holds it).
    ref = 1 + (cfg.get("races") or {}).get("reference_race_bonus", 25) / 100
    floor = flat * mult / ref
    computed = _c(cfg, "absorb", "red_race_share", 0.35) * mult * year_end_reward_value(turn, state, cfg, red_level_bonus=1)
    return max(computed, floor)


def red_energy_value(state: RunState, cfg: dict) -> tuple[float, list[str]]:
    """Red's +50 energy at the one-turn energy price (the part that fits under max energy)."""
    gain = min(_sec(cfg, "absorb").get("red_energy", 50), max(state.max_energy - state.energy, 0))
    if not gain:
        return 0.0, []
    return gain * energy_price(state, cfg), [f"Red +{gain} energy"]


def active_value(color: Color, cmd: Command, state: RunState, cfg: dict,
                 with_energy: bool = True) -> tuple[float, list[str]]:
    """One-turn value of absorbing `color` right before `cmd` (Red's energy left out when
    `with_energy` is false: composites list it as its own term, `red_energy`)."""
    a, w = _sec(cfg, "absorb"), _sec(cfg, "weights")
    ok = 1.0 - cmd.fail_rate
    if color == Color.BLUE:
        if cmd.kind != "train" or not cmd.supports:
            return 0.0, []
        if blue.enabled(cfg):
            parts, notes = blue.rewards(cmd, state, cfg)
            normal = click_hint_value(cmd.supports, state, cfg) + supports_bond_value(cmd.supports, state, cfg)
            anc = next((s for s in cmd.supports if s.is_ancestors), None)
            if anc and PURE_PASSION not in state.conditions:
                normal += pure_passion_chance(anc.bond, cfg) * pure_passion_value(state, cfg)
            return sum(parts.values()) - ok * normal, notes
        heads = len(cmd.supports)
        sp = blue_sp(cmd.supports, state.sp_bonus_on_board)
        # Blue hints every card; the click alone would have given one of the icon cards' hints.
        new_hints = heads - (1 if any(s.has_hint for s in cmd.supports) else 0)
        hints_v = (sum(hint_value(s, state, cfg)[0] for s in cmd.supports)
                   - click_hint_value(cmd.supports, state, cfg))
        bond_v = (supports_bond_value(cmd.supports, state, cfg, blue=True)
                  - supports_bond_value(cmd.supports, state, cfg))
        v = ok * (sp * sp_weight(state, cfg) + hints_v * a.get("blue_hint_value", 0.5) + bond_v)
        why = f"Blue: {heads} head(s) ≈ +{sp} SP, {new_hints} new hint(s)"
        if bond_v >= 1:
            why += f", +{_sec(cfg, 'bond')['hint']} bond each"
        return v, [why]
    if color == Color.YELLOW:
        if cmd.kind != "train":
            return 0.0, []
        n = new_rainbows(cmd.supports)
        if not n:
            return 0.0, []
        stats = ok * gains_value(cmd.gains, state, cfg)
        v = n * (a.get("yellow_gain_frac", 0.25) * stats + ok * a.get("yellow_sp_per_rainbow", 6) * sp_weight(state, cfg))
        return v, [f"Yellow: {n} new rainbow(s)"]
    # Red
    v, reasons = red_energy_value(state, cfg) if with_energy else (0.0, [])
    if state.mood < 5:
        v += mood_change_value(5 - state.mood, state, cfg)
        reasons.append("max mood")
    if state.turn in cal.RED_ANCHORS or (state.turn == cal.GROWTH_RACE_TURN and pacing.rae_enabled(cfg)):
        v += red_race_bonus(cfg, state)
        rb = f", Race Bonus {state.race_bonus}%" if state.race_bonus is not None else ""
        reasons.append(f"+35% scenario race rewards (turn {state.turn}{rb})")
    return v, reasons


def next_tree_pace(state: RunState, cfg: dict, wait: int) -> pacing.Pace:
    """Pace of the tree started after holding the current Wisdom for `wait` turns."""
    turn = state.turn + wait + 1
    rae = pacing.rae_enabled(cfg)
    start = state.year_start_bursts if rae else None
    if rae and cal.year(turn) != cal.year(state.turn):
        # A T48 activation belongs to Classic. A T49 activation belongs to Senior.
        start = state.total_bursts + int(cal.year(turn - 1) != cal.year(turn))
    return pacing.pace(turn, 0, False, state.total_bursts + 1, rae=rae, year_start=start,
                       include_junior_red=_c(cfg, "pacing", "junior_red"), buffer=_c(cfg, "pacing", "buffer"))


def tomorrow_race_shards(state: RunState) -> bool:
    """Tomorrow's objective race drops 2 shards that a later tree could use. Not when no
    race can run tomorrow (before the debut, finals turns 73-77), nor on the GM final (78):
    nothing pops after it."""
    nxt = state.turn + 1
    return (state.objective_race_next_turn and cal.race_available(nxt, state.debut_turn)
            and nxt < cal.GM_TURN)


def hold_cost(state: RunState, cfg: dict, turns: int = 1) -> tuple[float, list[str]]:
    """Value lost by keeping a full tree for `turns` more turns.

    A full tree takes nothing, so those turns' fragments (2 if tomorrow is an objective
    race) are lost for the next tree. That matters in proportion to the next tree's pace:
    with slack left after the wait (VF: "positive slack -> a 1-turn hold is OK") only
    `fragments.hold_slack_mult` of it counts; with none, the full value times its pressure.
    Nothing is lost when no further tree can fill before the last turn.
    """
    fc = _sec(cfg, "fragments")
    if cal.LAST_TURN - (state.turn + turns) < pacing.min_collect_turns(0) + 1:
        return 0.0, ["no later tree can fill: holding is free"]
    obj_next = tomorrow_race_shards(state)
    first = 2.0 if obj_next else fc["avg_per_turn"]
    lost = first + (turns - 1) * fc["avg_per_turn"]
    wv = expected_wisdom_value(state, cfg, {c: 1 / 3 for c in Color})
    nxt = next_tree_pace(state, cfg, turns)
    if nxt.slack is not None and nxt.slack < 1:
        mult, why = pacing.pressure(nxt), f"next tree has no slack (deadline {nxt.deadline})"
    else:
        mult, why = fc.get("hold_slack_mult", 0.25), "next tree has slack"
    reasons = [why]
    if obj_next:
        reasons.insert(0, "tomorrow's objective race gives 2 shards a full tree can't take")
    return lost * wv / TREE_SIZE * mult, reasons


def hold_value(color: Color, state: RunState, cfg: dict, p: pacing.Pace, press: float,
               ) -> tuple[float, list[str], int]:
    """What waiting can gain. Returns (value before costs, reasons, turns to wait)."""
    a, w = _sec(cfg, "absorb"), _sec(cfg, "weights")
    if color == Color.RED:
        # Hold Red for the next anchor A when it is close (red_hold_max), or when a fresh
        # tree started next turn could not be full by A-1 even with doubles every turn
        # (2 x (A - t - 1) < 8): absorbing now would lose the anchor's +35% (run 3, t68:
        # Red ready 4 turns before 72, absorbed, the new tree filled on 73). The far hold
        # is capped at red_hold_far_max turns; hold_cost weighs the lost shards.
        anchor = next_anchor(state.turn, cfg, after=True)
        if pacing.rae_enabled(cfg) and state.turn < cal.GROWTH_RACE_TURN and state.total_bursts >= 3:
            anchor = cal.GROWTH_RACE_TURN
        if anchor is not None:
            wait = anchor - state.turn
            if wait <= a["red_hold_max"]:
                return red_race_bonus(cfg, state, anchor), [f"hold Red for the anchor on turn {anchor} ({cal.label(anchor)})"], wait
            if wait <= a["red_hold_far_max"] and not pacing.fresh_tree_can_fill(state.turn, anchor):
                return red_race_bonus(cfg, state, anchor), [
                    f"hold Red for turn {anchor} ({cal.label(anchor)}): a new tree can't be full by "
                    f"{pacing.full_by(anchor)}"], wait
        return 0.0, ["Red has no anchor within reach: an energy / pacing pop"], 1
    if state.turn <= cal.JUNIOR_RED_ANCHOR and not _c(cfg, "pacing", "junior_holds"):
        return 0.0, ["Junior: don't hold a Wisdom, more shards beat a better burst (VF)"], 1
    nxt = next_tree_pace(state, cfg, 1)
    if (p.slack is not None and p.slack <= 0) or (nxt.slack is not None and nxt.slack < 1):
        return 0.0, ["no slack: waiting costs pace"], 1
    if color == Color.BLUE:
        heads = a["blue_min_cards"] - 0.5
        if blue.use_observed_wait(cfg):
            v = heads * blue.wait_per_card(state, cfg)
        else:
            v = heads * 20 * sp_weight(state, cfg) + heads * w["hint"] * a.get("blue_hint_value", 0.5)
        v += heads * bond_value(40, _sec(cfg, "bond")["hint"], state, cfg)     # Blue's hint bond on each head
        return v, [f"wait for {a['blue_min_cards']}+ heads"], 1
    # VF: 2 new rainbows = neutral, 3+ = good. Waiting is worth a (min - 1)-rainbow absorb on
    # this turn's best training, so a board with `yellow_min_new_rainbows` beats waiting.
    n = a["yellow_min_new_rainbows"] - 1
    trains = [c for c in state.commands if c.kind == "train" and c.enabled]
    typical = max((gains_value(c.gains, state, cfg) for c in trains),
                  default=(cfg.get("wisdom") or {}).get("typical_training", 50))
    v = n * (a.get("yellow_gain_frac", 0.25) * typical + a.get("yellow_sp_per_rainbow", 6) * sp_weight(state, cfg))
    return v, [f"wait for {a['yellow_min_new_rainbows']}+ new rainbows"], 1


def composites(state: RunState, cfg: dict, target: Color | None, p: pacing.Pace, press: float,
               ) -> list[Recommendation]:
    """Ranked options on a Wisdom-ready turn: absorb + action, hold + action."""
    color, sure = wisdom_colour(state, cfg, target)
    out: list[Recommendation] = []
    level_v, level_r = wisdom_level_value(state, color, cfg)
    later_v, _ = wisdom_level_value(state, color, cfg, state.turn + 1)
    wait_v, wait_r, wait_turns = hold_value(color, state, cfg, p, press)
    cost, cost_r = hold_cost(state, cfg, wait_turns)
    first_r = cost_r[:1] if tomorrow_race_shards(state) else []
    later_v = wisdom_level_value(state, color, cfg, state.turn + wait_turns)[0] if wait_turns > 1 else later_v
    red_state = None
    if color == Color.RED:
        red_state = copy.copy(state)
        red_state.energy = min(state.energy + _sec(cfg, "absorb").get("red_energy", 50), state.max_energy)
        red_state.mood = 5
    for cmd in (c for c in state.commands if c.enabled):
        base = score_command(cmd, state, cfg, target, press)
        h = Recommendation(cmd, 0, dict(base.breakdown), list(base.reasons), hold=True,
                           energy=base.energy, wait=wait_turns)
        h.breakdown["wisdom"] = round(later_v, 1)
        h.breakdown["wait"] = round(wait_v, 1)
        h.breakdown["hold_cost"] = round(-cost, 1)
        h.reasons = wait_r + cost_r[-1:] + h.reasons
        out.append(h)
        # The packet describes the board before Red. Keep the hold option intact.
        if red_state and cmd.kind == "train" and cmd.fail_rate:
            cmd = copy.copy(cmd)
            settings = lookahead.settings(cfg)
            zero = settings["wit_fail_zero" if cmd.id == "wit" else "fail_zero"]
            cmd.fail_rate = min(cmd.fail_rate, max(0.0, settings["fail_slope"] * (zero - red_state.energy)))
        trial_blue = color == Color.BLUE and blue.enabled(cfg) and cmd.kind == "train"
        ab = score_command(cmd, red_state or state, cfg, target, press, absorb_blue=trial_blue)
        if trial_blue:
            # The refreshed board uses the same component calculation as this composite.
            act, act_r = ab.breakdown["active"], []
        else:
            act, act_r = active_value(color, cmd, state, cfg, with_energy=False)
        if color == Color.RED:
            rv, rr = red_energy_value(state, cfg)
            act_r = rr + act_r
        r = Recommendation(cmd, 0, dict(ab.breakdown), first_r + act_r + level_r + ab.reasons, absorb=color,
                           energy=ab.energy)
        if color == Color.RED and rv:
            r.breakdown["red_energy"] = round(rv, 1)
        r.breakdown["wisdom"] = round(level_v, 1)
        r.breakdown["active"] = round(act, 1)
        if sure < 1:
            r.reasons.insert(0, f"colour {sure:.0%} sure")
        out.append(r)
    for r in out:
        r.score = round(sum(r.breakdown.values()), 1)
    return out


def absorb_text(state: RunState, ranked: list[Recommendation]) -> str | None:
    """One line of absorb advice, generated from the ranked composites."""
    if not state.wisdom_ready or not ranked:
        return None
    best = ranked[0]
    colour = (best.absorb or next((r.absorb for r in ranked if r.absorb), None))
    name = colour.value.upper() if colour else "the Wisdom"
    alt = next((r for r in ranked if (r.absorb is None) != (best.absorb is None)), None)
    gap = f" (+{best.score - alt.score:.0f} over {alt.label})" if alt else ""
    why = "; ".join(best.reasons[:2])
    if best.absorb is not None:
        return f"Absorb {name} now, then {best.command.id}{gap}: {why}."
    return f"Hold {name} and {best.command.id}{gap}: {why}."


# ---------------------------------------------------------------- reminders

def junior_check(state: RunState, cfg: dict) -> str | None:
    """VF's restart benchmark at the end of Junior: 3 bursts + 4 shards (3.5 bursts)."""
    jc = _c(cfg, "pacing", "junior_check") or {}
    turn = jc.get("turn", cal.GROWTH_RACE_TURN)
    if not jc or state.turn not in (turn, turn + 1):
        return None
    bursts, shards = state.total_bursts, len(state.tree)
    if pacing.rae_enabled(cfg):
        if state.turn == turn + 1:
            bursts = (state.year_start_bursts if state.year_start_bursts is not None
                      else bursts - int(state.absorbed_this_turn))
        progress = "on pace" if bursts >= 4 else "aim for four uses, with room to catch up in Classic"
        return f"Junior: {bursts} Wisdoms used, {progress}."
    want = jc.get("bursts", 3) + jc.get("shards", 4) / TREE_SIZE
    have = bursts + shards / TREE_SIZE
    lv = state.goddess_levels
    head = (f"End of Junior: {bursts} burst(s) "
            f"({lv.get(Color.BLUE, 0)}/{lv.get(Color.RED, 0)}/{lv.get(Color.YELLOW, 0)} B/R/Y) + {shards} shard(s)")
    if have >= want:
        return (f"{head}, on VF's pace ({jc.get('bursts', 3)} + {jc.get('shards', 4)}). Classic needs 4 bursts. "
                "1/1/1 doesn't matter: 2/1/0 with 6-8 shards is better.")
    return (f"{head}, behind VF's benchmark of {jc.get('bursts', 3)} + {jc.get('shards', 4)}: "
            "he restarts runs here. Otherwise push for 4 bursts in Classic.")


def classic_targets(cfg: dict):
    check = _c(cfg, "pacing", "classic_check")
    return ChainMap(check, DEFAULTS["pacing"]["classic_check"]) if check else None


def classic_check(state: RunState, cfg: dict) -> str | None:
    """Charles's end-of-Classic targets, with a flexible Stamina/Guts split."""
    check = classic_targets(cfg)
    if not check or state.turn not in (check["turn"], check["turn"] + 1):
        return None
    stats = state.stats
    if not all(s in stats for s in STATS):
        return None
    fixed = ", ".join(f"{key.title()} {stats[key]}/{check[key]}" for key in ("speed", "power", "wit"))
    combined = stats["stamina"] + stats["guts"]
    return (f"End of Classic (Charles): {fixed}. "
            f"Stamina + Guts {combined} (aim for ~{check['stamina_guts']} if needed).")


CLASSIC_END = 48


def capped_gain(state, gains, stat):
    return min(gains.get(stat, 0), max(0, state.cap(stat) - state.stats[stat]))


def race_pace_factor(state, cfg, rec, race, deadline):
    """Discount only the extra pace credit. The main score already prices energy and objectives."""
    if rec.breakdown.get("objective_goal", 0) > 0:
        return 1.0, "deadline"
    settings = lookahead.settings(cfg)
    energy = lookahead.energy_after(rec, state, cfg)
    risk = max(0, settings["fail_zero"] - energy) * settings["fail_slope"]
    factor = max(0, 1 - risk)
    reasons = [f"{energy} energy after"] if risk else []
    if state.objective_race_next_turn or state.turn + 1 in state.objective_turns:
        return factor * 0.5, ", ".join(reasons + ["goal next turn"])

    # Waiting is more attractive if we can already enter an equally suitable race
    # with at least as many fans before the checkpoint. Avoid assuming today's win.
    from .parse import default_master
    master = default_master()
    calendar = master.career_calendar()
    for turn in range(state.turn + 1, min(deadline, state.turn + 2) + 1):
        if turn in state.objective_turns:
            continue
        for pid in calendar.get(turn, ()):
            course = master.program_course.get(pid)
            info = master.career_program(pid)
            if not course or not info or not 0 < info[3] <= race.grade_id:
                continue
            if master.required_fans(pid) > state.fans or master.winning_fans(pid) < master.winning_fans(race.program):
                continue
            fit, _ = racelist.course_fit(state, course[1], course[2], cfg)
            if fit >= race.fit:
                return factor * 0.5, ", ".join(reasons + [f"similar race T{turn}"])
    return factor, ", ".join(reasons)


def classic_shortfall(state, curve, check, key, progress):
    stats = key.split("_")
    start = sum(curve.start.get(s, 120) for s in stats)
    target = min(check[key], sum(state.cap(s) for s in stats))
    return start + progress * (target - start) - sum(state.stats[s] for s in stats)


def apply_classic_pace(state, cfg, recs, races=()):
    """Reward closing the next turn's shortfall, using the curve up to the WBC."""
    check = classic_targets(cfg)
    if not check or state.turn > check["turn"]:
        return
    curve = load_curve(cfg)
    # Turn 49 is the first snapshot including the turn 48 action.
    progress = curve.cum(state.turn + 1) / max(1, curve.cum(check["turn"] + 1))
    needs = []
    for key in ("speed", "power", "wit", "stamina_guts"):
        stats = key.split("_")
        if not all(s in state.stats for s in stats):
            continue
        short = classic_shortfall(state, curve, check, key, progress)
        if short > 0:
            needs.append((stats, short, 0.5 if key == "stamina_guts" else 1.0))
    if not needs:
        return
    race = races[0] if races and _c(cfg, "pacing", "classic_races", True) else None
    for r in recs:
        cmd = r.command
        note = ""
        if cmd.kind == "train":
            scale = 1 - cmd.fail_rate
            gains = cmd.gains
        elif cmd.kind == "race" and not cmd.objective and race and race.grade_id:
            # Use only the optional entry, even on a turn with an automatic race.
            stats, _ = race_gains(state, cfg, grade=race.grade_id)
            gains = dict.fromkeys(STATS, stats * race.fit / len(STATS))
            scale, note = race_pace_factor(state, cfg, r, race, check["turn"])
        else:
            continue
        bonus = 0
        labels = []
        for stats, short, weight in needs:
            gain = sum(capped_gain(state, gains, s) for s in stats)
            if gain > 0:
                bonus += weight * min(short, gain)
                labels.append("+".join(stats))
        bonus = round(bonus * scale * (0.5 + progress), 1)
        if bonus:
            r.breakdown["classic_pace"] = bonus
            r.score = round(r.score + bonus, 1)
            r.reasons.append(f"Classic pace +{bonus:g} ({', '.join(labels)})" + (f", {note}" if note else ""))


def prefer_late_wit(state, cfg, ranked):
    """Compare trainings within each Wisdom decision, leaving higher-ranked races and recovery alone."""
    check = classic_targets(cfg)
    if not check or not _c(cfg, "pacing", "late_wit", False):
        return
    end = check["turn"]
    if not end - 12 < state.turn <= end or not all(k in state.stats for k in ("speed", "power", "wit")):
        return
    curve = load_curve(cfg)

    def short(stat, ahead):
        progress = curve.cum(min(end + 1, state.turn + 1 + ahead)) / max(1, curve.cum(end + 1))
        return classic_shortfall(state, curve, check, stat, progress)

    need = short("wit", 3)
    if need <= 0:
        return
    for wit in [r for r in ranked if r.command.kind == "train" and r.command.id == "wit"]:
        best = next(r for r in ranked if r.absorb == wit.absorb and r.command.kind in ("train", "race"))
        a, b = wit.command, best.command
        if best is wit or b.kind != "train" or a.fail_rate > b.fail_rate:
            continue
        # Protect the primary training over the same window and any secondary
        # Speed/Power gain needed immediately, even when Wit is safer.
        if any(short(k, 3 if k == b.id else 0) > 0 and a.gains.get(k, 0) < b.gains.get(k, 0)
               for k in ("speed", "power")):
            continue
        lost_sp = max(0, b.sp * (1 - b.fail_rate) - a.sp * (1 - a.fail_rate))
        if lost_sp > 5:
            continue
        gain = min(need, capped_gain(state, a.gains, "wit"))
        bonus = round(0.6 * gain * (1 - a.fail_rate) - 2 * lost_sp, 1)
        if wit.score + bonus <= best.score:
            continue
        # Stop at the next higher score so a race, recovery or different Wisdom
        # decision cannot be displaced. Stable sorting preserves earlier ties.
        index = ranked.index(best)
        if index:
            bonus = min(bonus, ranked[index - 1].score - wit.score)
        if bonus <= 0:
            continue
        wit.breakdown["late_wit"] = round(bonus, 6)
        wit.score = round(wit.score + bonus, 6)
        wit.reasons.insert(0, f"Classic Wit pace: {need:.0f} needed over the next {min(4, end-state.turn+1)} turns")
        ranked.sort(key=lambda r: r.score, reverse=True)


def late_power_pressure(ranked, gap, limit, weight, capped):
    """After Classic: points per Power the gap past the limit grows or shrinks, instead of a ceiling."""
    for r in ranked:
        if r.command.kind != "train":
            continue
        after = gap + capped(r, "guts") - capped(r, "power")
        change = max(0, after - limit) - max(0, gap - limit)
        points = -round(weight * change * (1 - r.command.fail_rate), 1)
        if points:
            r.breakdown["power_gap"] = points
            r.score = round(r.score + points, 6)
            r.reasons.append(f"{'Narrows' if change < 0 else 'Widens'} Power deficit to {after} (limit {limit})")
    ranked.sort(key=lambda r: r.score, reverse=True)


def apply_power_limit(state, cfg, ranked):
    """After all other scoring, keep unsafe previews below alternatives, even on burst turns.
    After Classic the limit is only a mild pressure (`pacing.late_power_weight`)."""
    limit = _c(cfg, "pacing", "max_power_deficit")
    if limit is None or not {"power", "guts"} <= state.stats.keys():
        return
    gap = state.stats["guts"] - state.stats["power"]
    weight = _c(cfg, "pacing", "late_power_weight")
    if weight is not None and state.turn > CLASSIC_END:
        late_power_pressure(ranked, gap, limit, weight, lambda r, k: capped_gain(state, r.command.gains, k))
        return
    unsafe = []
    allowed = []
    for r in ranked:
        cmd = r.command
        if cmd.kind == "train":
            after = gap + capped_gain(state, cmd.gains, "guts") - capped_gain(state, cmd.gains, "power")
            if after > limit:
                unsafe.append((r, after))
                continue
            if gap > limit:
                r.reasons.insert(0, "Restores Power within the Guts limit")
        allowed.append(r)
    if not unsafe:
        return
    # If already behind and no training fixes it, prefer the smallest remaining gap.
    if not any(r.command.kind == "train" for r in allowed):
        # A rest cannot repair an existing deficit. Let the best recovery compete normally.
        best_gap = min(after for _, after in unsafe)
        if best_gap < gap:
            for r, after in unsafe:
                if after == best_gap:
                    bonus = round((gap - after) * (1 - r.command.fail_rate), 1)
                    r.breakdown["power_recovery"] = bonus
                    r.score += bonus
                    r.reasons.insert(0, f"Narrows Power deficit to {after} (limit {limit})")
                    allowed.append(r)
            unsafe = [(r, after) for r, after in unsafe if after != best_gap]
    ceiling = min((r.score for r in allowed), default=None)
    for gap_after in sorted({gap for _, gap in unsafe}):
        group = [r for r, after in unsafe if after == gap_after]
        penalty = 0 if ceiling is None else max(0, max(r.score for r in group) - ceiling + 1)
        for r in group:
            r.reasons.insert(0, f"Power would trail Guts by {gap_after} (limit {limit})")
            if penalty:
                r.breakdown["power_limit"] = -round(penalty, 6)
                r.score = round(r.score - penalty, 6)
        ceiling = min(r.score for r in group)
    ranked.sort(key=lambda r: r.score, reverse=True)


def power_balance(state: RunState, cfg: dict) -> str | None:
    limit = _c(cfg, "pacing", "max_power_deficit")
    if not {"guts", "power"} <= state.stats.keys():
        return None
    gap = state.stats["guts"] - state.stats["power"]
    if limit is None or gap <= limit:
        return None
    return (f"Power is {gap} below Guts. Gain {gap - limit} Power to get within "
            f"{limit} of Guts (Charles).")


def ramonu_reminder(state: RunState, cfg: dict) -> str | None:
    """Ramonu on a 4+ head training (or rainbowed on 3+) while few speed skills are learned:
    check the shop for speed skills at hint 4-5, or corner / straight ones at hint 3 (VF)."""
    from .master import ANY_SKILL, RAMONU_WIT
    from .parse import default_master
    rc = _sec(cfg, "ramonu")
    if state.velocity_skills is None or state.velocity_skills >= rc["max_skills"]:
        return None
    spots = []
    for c in state.commands:
        if c.kind != "train" or not c.enabled:
            continue
        ram = next((s for s in c.supports if s.card_id == RAMONU_WIT), None)
        heads = len(c.supports)
        if ram and (heads >= rc["heads"] or (ram.is_friendship and heads >= rc["rainbow_heads"])):
            spots.append(f"{c.id} ({heads} heads{', rainbow' if ram.is_friendship else ''})")
    if not spots:
        return None
    m = default_master()
    picks, listed = [], set()
    # Every velocity skill counts for her, ◎ and gold included; a higher tier needs its lower
    # ones (bought with it, each counting too when it is a velocity skill).
    order = sorted(state.speed_skill_hints.items(),
                   key=lambda kv: (m.skill_meta[kv[0]].group_rate if kv[0] in m.skill_meta else 0,
                                   -kv[1], m.skill_cost.get(kv[0], 0)))
    for sid, lvl in order:
        part = sid in m.course_part_skills
        if lvl < rc["min_hint"] and not (part and lvl >= rc["course_part_min_hint"]):
            continue
        if skill_relevance(m.skill_tags.get(sid, ANY_SKILL), state, cfg) < 0.99:
            continue
        meta = m.skill_meta.get(sid)
        lower = [s for s in m.skill_groups.get(meta.group, ()) if 0 < m.skill_meta[s].group_rate < meta.group_rate
                 and s not in state.learned_skills and s not in listed] if meta else []
        listed.add(sid)
        extra = f", with {', '.join(m.skill_names.get(s, str(s)) for s in lower)}" if lower else ""
        picks.append(f"{m.skill_names.get(sid, sid)} (hint {lvl}{', corner/straight' if part else ''}{extra})")
    if not picks:
        return None
    return (f"Ramonu on {', '.join(spots)} with {state.velocity_skills}/{rc['max_skills']} speed skills: "
            f"buy before training for her TE. Shop: {'; '.join(picks[:4])}")


def race_list(state: RunState, cfg: dict) -> list:
    """The races on offer, ranked, when racing is an option this turn (not on objective turns)."""
    if not any(c.kind == "race" and c.enabled for c in state.commands):
        return []
    try:
        return racelist.rank_races(state, cfg)
    except Exception:              # noqa: BLE001 – advice extra, never break the main ranking
        return []


def reminders(state: RunState, cfg: dict) -> list[str]:
    checks = (junior_check, classic_check, power_balance, ramonu_reminder)
    return [message for check in checks if (message := check(state, cfg))]


# ---------------------------------------------------------------- entry point

def advise(state: RunState, cfg: dict, store: TargetStore | None = None,
           targets: Targets | None = None) -> Advice:
    """Rank the actions. Targets: `targets` if given, else resolved from `store` (the panel's
    overrides), the aptitude suggestion and config.build (gm.targets.resolve_targets)."""
    state.stat_model = build_model(state, cfg, targets, store)
    from . import dates
    best = dates.best_date(state, cfg) if state.goddess_dates_done is not None else None
    if best and best[0] in dates.GODDESSES:
        state.goddess_outing_pick = Color((dates.table().get(best[0]) or {}).get("colour", "red"))
    if state.races_on_offer:
        from .parse import default_master
        master = default_master()
        eligible = frozenset(pid for pid in state.races_on_offer if master.required_fans(pid) <= state.fans)
        if eligible != state.races_on_offer:
            # Keep forced races and the original packet intact for re-evaluation.
            state = copy.copy(state)
            state.races_on_offer = eligible
            if not eligible:
                state.commands = [c for c in state.commands if c.kind != "race" or c.objective]
    rae = pacing.rae_enabled(cfg)
    anchor = pacing.next_red_anchor(state.turn, state.total_bursts >= 3) if rae else None
    p = pacing.pace(state.turn, len(state.tree), state.wisdom_ready, state.total_bursts,
                    rae=rae, year_start=state.year_start_bursts if rae else None,
                    extra_capacity=pacing.guides_capacity(state, anchor) if anchor and not state.wisdom_ready else 0,
                    include_junior_red=_c(cfg, "pacing", "junior_red"), buffer=_c(cfg, "pacing", "buffer"))
    press = pacing.pressure(p)
    target, why = choose_target(state, cfg, p)
    probs = wisdom_color_probs(state.tree_colors, future_mix(cfg))
    if state.wisdom_ready and len(state.tree) >= TREE_SIZE:
        recs = composites(state, cfg, target, p, press)
    else:
        fill = state.turn + pacing.min_collect_turns(len(state.tree))
        wv = cv = None
        if cfg.get("wisdom"):
            wv = expected_wisdom_value(state, cfg, probs, fill)
            cv = colour_values(state, cfg, target, p, fill)
        recs = [score_command(c, state, cfg, target, press, wv, cv) for c in state.commands if c.enabled]
    if lookahead.enabled(cfg) and recs:
        lookahead.apply(state, cfg, recs)
    plan = None
    if recs and (planner.settings(cfg)["enabled"] or planner.scoring(cfg)):
        fill = state.turn + pacing.min_collect_turns(len(state.tree))
        plan = planner.build(state, cfg, recs, p,
                             colour_values(state, cfg, target, p, fill) if cfg.get("wisdom") else None)
        if planner.scoring(cfg):
            planner.apply(state, cfg, recs, plan)
    races = race_list(state, cfg)
    apply_classic_pace(state, cfg, recs, races)
    ranked = sorted(recs, key=lambda r: r.score, reverse=True)
    if ranked:
        from . import wisdom_trial
        if wisdom_trial.enabled(cfg):
            wisdom_trial.rerank(state, ranked, cfg)
        elif wisdom_trial.adjust_low_energy(state, ranked, _sec(cfg, "weights")["energy_low"]):
            ranked.sort(key=lambda r: r.score, reverse=True)
    prefer_late_wit(state, cfg, ranked)
    apply_power_limit(state, cfg, ranked)
    from .events import advise_event, shard_value   # local: gm.events uses this module's value functions
    from .parse import default_master
    fill = state.turn + pacing.min_collect_turns(len(state.tree))
    ctx = {"target": target, "press": press,
           "wisdom_v": expected_wisdom_value(state, cfg, probs, fill) if cfg.get("wisdom") else None,
           "cvals": colour_values(state, cfg, target, p, fill) if cfg.get("wisdom") else None}
    pick = None
    anc: tuple[Color | None, str] = (None, "")
    if not state.wisdom_ready and len(state.tree) < TREE_SIZE:
        # Milestone 5: the colour pick is scored like the event itself (the shard's fragment
        # value per colour); the slot rule (`ancestors_pick`) is kept as the explanation.
        vals = {c: shard_value(c, state, cfg, ctx) for c in (Color.BLUE, Color.RED, Color.YELLOW)}
        best = max(vals, key=vals.get)
        rule, rule_why = ancestors_pick(state, len(state.tree), target)
        why = rule_why if rule == best else "shard value " + " / ".join(
            f"{c.value[0].upper()} {v:.0f}" for c, v in vals.items())
        anc = (best, why)
        pick = f"If Ancestors' event fires: pick {best.value.upper()} ({why})"
    ctx["ancestors"] = anc
    event = None
    if state.event is not None and state.event.is_choice:
        event = advise_event(state, cfg, ctx, default_master())
        pick = None                 # the event card says it
    return Advice(
        turn_label=cal.label(state.turn),
        ranked=ranked,
        absorb=absorb_text(state, ranked),
        plan_status=status_lines(load_plan(cfg), state.goddess_levels, state.turn),
        target_color=target,
        target_reason=why,
        wisdom_probs=probs,
        pace=p,
        ancestors_pick=pick,
        stats=state.stat_model,
        event=event,
        reminders=reminders(state, cfg),
        races=races,
        race_result=(state.race_result, racelist.continue_advice(state, state.race_result, cfg))
        if state.race_result is not None else None,
        skills=skill_advice(state, cfg),
        plan=planner.outline(state, cfg, ranked[0], plan)
        if plan and ranked and planner.settings(cfg)["enabled"] else None,
    )


def skill_advice(state: RunState, cfg: dict):
    from . import skills
    try:
        return skills.advise(state, cfg)
    except Exception:              # noqa: BLE001 – advice extra, never break the main ranking
        return None


def option_label(rec: Recommendation, state: RunState | None = None, adv: Advice | None = None) -> str:
    """Short label of a ranked option ("speed", "absorb red + race", "hold + wit")."""
    return rec.label
