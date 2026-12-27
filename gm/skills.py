"""Milestone 7: what to buy in the skill shop, when, and the evolutions it leads to.

The shop opens on the client without a packet; what it offers comes with every turn:

* hinted skills (`skill_tips_array`, by skill group and rarity, with the hint level);
* the trainee's own skills (master.mdb `available_skill_set`, by talent rank);
* removing a negative skill already held (a purchase of its id removes the penalty);
* a higher tier needs the lower ones in its group (○ before ◎, white before gold: `group_rate`).

Price = base cost (`single_mode_skill_need_point`) x (1 - hint discount), floored per skill
(10/20/30/35/40% at hint 1-5; Fast Learner another 10%). Checked on every recorded purchase.

Value (1.0 = a white speed / acceleration skill that fits the run):

* tier: white / ○ 1.0, ◎ on top of ○ +0.5, gold on top of its white +1.5;
* effect: speed / acceleration 1.0, recovery by distance, navigation, passives, debuffs, gate
  less (`skills.effect`);
* fit: a style / distance / ground the run doesn't use -> `skills.irrelevant`; course, season,
  weather and ground-condition skills x `skills.situational`;
* evolutions: a skill that counts toward an unmet "Obtain at least N ... skills" condition of
  the trainee's evolutions gets `skills.evolution_value` / skills still needed.

The end-of-run list is the best set within the SP (group knapsack, tiers bought in order). Buy
now only what that list would buy anyway and whose price can't drop much more (hint 4+), before
the scenario races or when Ramonu wants velocity skills.

The parent list spends the same SP on white sparks instead: ParentGoal.
"""
from __future__ import annotations

import copy
import math
import re
from dataclasses import dataclass, field

from . import calendar as cal
from .state import RunState

DISCOUNT = (0.0, 0.10, 0.20, 0.30, 0.35, 0.40)
FAST_LEARNER = 7                     # chara_effect id
DEFAULTS = {
    "tier": {"white": 1.0, "double": 0.5, "gold": 1.5, "inherited": 0.9},
    "effect": {"speed": 1.0, "navigation": 0.5, "passive": 0.35, "debuff": 0.3, "gate": 0.3, "other": 0.3,
               "recovery": {"short": 0.3, "mile": 0.6, "middle": 0.9, "long": 1.1}},
    "irrelevant": 0.05,
    "situational": 0.35,
    "wrong_position": 0.5,             # front-half skills for a back runner and the reverse
    "evolution_value": 3.0,
    "buy_now": {"min_hint": 4, "min_value": 0.8, "max": 3, "race_window": 3},
    # A PvP event's guide (data/pvp_skills.json): a listed skill's fit is its tier; unlisted x `unlisted`.
    "pvp": {"tiers": {0: 2.0, 1: 1.6, 2: 1.3, 3: 1.1, 4: 1.0}, "green": 1.0, "unlisted": 0.6},
}
PVP_STYLE = {"nige": "front", "senko": "pace", "sashi": "late", "oikomi": "end"}
_PVP_CACHE: dict[str, tuple[float, dict]] = {}
SPEED_ABILITIES = {21, 22, 27, 31}   # current speed, target speed, acceleration
RECOVERY, NAVIGATION, GATE = 9, 28, 10
SITUATIONAL = re.compile(r"season==|weather==|ground_condition==|rotation==|track_id==|is_basis_distance|"
                         r"time==|post_number|is_dirtgrade|grade==")
STYLE_TAG = {"Front Runner": "101", "Pace Chaser": "102", "Late Surger": "103", "End Closer": "104"}
DIST_TAG = {"sprint": "201", "mile": "202", "medium": "203", "long": "204"}
SCENARIO_RACE_TURNS = (cal.GROWTH_RACE_TURN, cal.WBC_TURN, cal.SWBC_TURN, cal.GM_TURN)


def _cfg(cfg: dict) -> dict:
    out = copy.deepcopy(DEFAULTS)
    for k, v in (cfg.get("skills") or {}).items():
        out[k] = {**out[k], **v} if isinstance(out.get(k), dict) and isinstance(v, dict) else v
    return out


def _m():
    from .parse import default_master
    return default_master()


def price(sid: int, state: RunState, m=None) -> int:
    m = m or _m()
    meta = m.skill_meta.get(sid)
    lvl = state.skill_tips.get((meta.group, meta.rarity), 0) if meta else 0
    d = DISCOUNT[min(max(lvl, 0), 5)] + (0.1 if FAST_LEARNER in state.conditions else 0.0)
    return math.floor(m.skill_cost.get(sid, 0) * (1 - d) + 1e-9)


def sp_spent(state: RunState, m=None) -> int:
    """SP spent on skills so far this run. Hints stay in `skill_tips_array` after a purchase, so
    each owned skill is priced as it was bought; the unique skill (rarity 3+) came free."""
    m = m or _m()
    return sum(price(s, state, m) for s in state.learned_skills
               if s in m.skill_meta and m.skill_meta[s].rarity < 3 and m.skill_meta[s].group_rate > 0)


def hint_level(sid: int, state: RunState, m=None) -> int:
    m = m or _m()
    meta = m.skill_meta.get(sid)
    return state.skill_tips.get((meta.group, meta.rarity), 0) if meta else 0


# ---------------------------------------------------------------- value

def effect_mult(sid: int, state: RunState, cfg: dict, m=None) -> tuple[float, str]:
    m = m or _m()
    meta = m.skill_meta[sid]
    e = _cfg(cfg)["effect"]
    best, what = e["other"], "other"
    for a, t in meta.abilities:
        if t not in (0, 1):
            v, k = e["debuff"], "debuff"
        elif a in SPEED_ABILITIES:
            v, k = e["speed"], "speed"
        elif a == RECOVERY:
            v, k = e["recovery"].get(_distance(state, cfg), 0.8), "recovery"
        elif a == NAVIGATION:
            v, k = e["navigation"], "navigation"
        elif a == GATE:
            v, k = e["gate"], "gate"
        elif meta.category == 0 or a in (1, 2, 3, 4, 5):
            v, k = e["passive"], "passive"
        else:
            continue
        if v > best:
            best, what = v, k
    return best, what


def _goal(state: RunState, cfg: dict):
    from . import evaluate as ev
    from .targets import run_goal
    try:
        return ev.stat_model(state, cfg).targets.goal or run_goal(state, cfg)
    except Exception:              # noqa: BLE001
        return run_goal(state, cfg)


def _distance(state: RunState, cfg: dict) -> str:
    return getattr(_goal(state, cfg), "distance", "middle")


def pvp_guide(event: str | None) -> list:
    """[style, category, tier, skill id] rows of a PvP event's guide (data/pvp_skills.json)."""
    if not event:
        return []
    from pathlib import Path
    import json
    from gm.paths import ROOT
    path = ROOT / "data" / "pvp_skills.json"
    try:
        mtime = path.stat().st_mtime
        hit = _PVP_CACHE.get(str(path))
        if not hit or hit[0] != mtime:
            hit = (mtime, json.loads(path.read_text(encoding="utf-8")).get("events") or {})
            _PVP_CACHE[str(path)] = hit
    except (OSError, ValueError):
        return []
    return (hit[1].get(event) or {}).get("skills") or []


def pvp_fit(sid: int, state: RunState, cfg: dict, m=None) -> tuple[float, str, bool] | None:
    """The run's PvP guide on this skill: its tier for the run's style (or everyone), counting
    any tier of the same skill group: (multiplier, why, listed). None when the run has no event
    with a guide."""
    m = m or _m()
    goal = _goal(state, cfg)
    rows = pvp_guide(getattr(goal, "event", None))
    if not rows:
        return None
    pc = _cfg(cfg)["pvp"]
    tiers = {int(k): float(v) for k, v in pc["tiers"].items()}
    style = PVP_STYLE.get(getattr(goal, "style", ""), "")
    group = m.skill_meta[sid].group if sid in m.skill_meta else None
    name = m.skill_names.get(sid)
    best = None
    for st, _cat, tier, rid in rows:
        if st not in ("everyone", style):
            continue
        same = (rid == sid or (group is not None and rid in m.skill_meta and m.skill_meta[rid].group == group)
                or (name and m.skill_names.get(rid) == name))   # a unique and its inherited copy share the name
        if not same:
            continue
        mult = float(pc["green"]) if tier is None else tiers.get(int(tier), 1.0)
        if best is None or mult > best[0]:
            best = (mult, f"{goal.event} guide: {'listed' if tier is None else f'T{tier}'}"
                          f"{'' if st == 'everyone' else ' for ' + st}")
    return (best[0], best[1], True) if best else (float(pc["unlisted"]), f"not in the {goal.event} guide", False)


def fit(sid: int, state: RunState, cfg: dict, m=None) -> tuple[float, str]:
    m = m or _m()
    pv = pvp_fit(sid, state, cfg, m)
    if pv is not None and pv[2]:
        return pv[0], pv[1]                          # the guide already judged course, season and position
    f, why = _fit(sid, state, cfg, m)
    if pv is not None:                               # an event with a guide that leaves this skill out
        return f * pv[0], "; ".join(x for x in (why, pv[1]) if x)
    return f, why


def _fit(sid: int, state: RunState, cfg: dict, m) -> tuple[float, str]:
    from .master import ANY_SKILL
    c = _cfg(cfg)
    rel = _goal(state, cfg).hint_relevance(m.skill_tags.get(sid, ANY_SKILL), c["irrelevant"])
    if rel < 1:
        return rel, "not this run's style / distance / ground"
    meta = m.skill_meta[sid]
    if SITUATIONAL.search(meta.condition) or any(t.startswith("6") for t in meta.tags):
        return c["situational"], "course / season / weather"
    style = getattr(_goal(state, cfg), "style", "senko")
    front = style in ("nige", "senko")
    if (front and re.search(r"order_rate>=?[5-9]\d", meta.condition)) or             (not front and re.search(r"order_rate<=?[1-5]\d|order==1|order<=[1-3]", meta.condition)):
        return c["wrong_position"], "position doesn't suit the style"
    return 1.0, ""


def tier_value(sid: int, cfg: dict, m=None) -> float:
    """What this tier adds on top of the tiers below it in its group."""
    m = m or _m()
    t = _cfg(cfg)["tier"]
    meta = m.skill_meta[sid]
    if meta.rarity >= 2:
        return t["gold"] if any(m.skill_meta[s].group_rate > 0 and m.skill_meta[s].rarity == 1
                                for s in m.skill_groups.get(meta.group, ())) else t["gold"] + t["white"]
    if sid >= 900000:
        return t["inherited"]                        # a parent's unique skill (inherited)
    return t["double"] if meta.group_rate >= 2 else t["white"]


# ---------------------------------------------------------------- evolutions

@dataclass
class Condition:
    id: int
    text: str
    current: int
    total: int

    @property
    def met(self) -> bool:
        return self.total > 0 and self.current >= self.total


@dataclass
class Evolution:
    skill: int
    name: str
    rank: int
    groups: list[list[Condition]]      # every group needed; any condition in a group does
    unlocked: bool                     # talent rank reached
    base: int | None = None            # the trainee's own skill at that rank, which evolves
    base_name: str = ""
    base_owned: bool = False

    @property
    def conditions_met(self) -> bool:
        return all(any(c.met for c in g) for g in self.groups)

    @property
    def ready(self) -> bool:
        return self.unlocked and self.base_owned and self.conditions_met

    def fixable(self) -> bool:
        """Every unmet condition group can still be met by buying skills."""
        return all(any(c.met or counts_toward(c.text, 0) is not None for c in g) for g in self.groups)


def _evolution_base(m, card_id, rank):
    bases = [b for b, r in m.card_skill_set.get(card_id, ()) if r == rank]
    return bases[0] if len(bases) == 1 else None


def evolutions(state: RunState, m=None) -> list[Evolution]:
    m = m or _m()
    prog = {cid: (cur, tot) for cid, cur, tot in state.skill_upgrades}
    out = []
    for sid, rank, conds in m.upgrades.get(state.card_id, ()):
        if sid in state.learned_skills:
            continue
        groups: dict[int, list[Condition]] = {}
        for num, _sub, cid in conds:
            cur, tot = prog.get(cid, (0, 0))
            groups.setdefault(num, []).append(Condition(cid, m.upgrade_text.get(cid, str(cid)), cur, tot))
        base = _evolution_base(m, state.card_id, rank)
        out.append(Evolution(sid, m.skill_names.get(sid, str(sid)), rank, list(groups.values()),
                             state.talent_level >= rank, base, m.skill_names.get(base, "") if base else "",
                             base is None or base in state.learned_skills))
    return out


def counts_toward(text: str, sid: int, m=None):
    """Whether skill `sid` counts for an "Obtain at least N ... skills" condition (None = the
    text isn't one)."""
    m = m or _m()
    meta = m.skill_meta.get(sid)
    mm = re.match(r'Obtain the skill "(.+)"', text)
    if mm:
        return meta is not None and m.skill_names.get(sid) == mm.group(1)
    mm = re.match(r"Obtain at least \d+ (?:skills? (that .+)|(.+?) skills?)$", text)
    if not mm:
        return None
    if meta is None:
        return False
    what = mm.group(1) or mm.group(2)
    for k, tag in {**STYLE_TAG, **{f"{d} race": t for d, t in DIST_TAG.items()}}.items():
        if what == k:
            return tag in meta.tags
    self_ab = {a for a, t in meta.abilities if t in (0, 1)}
    return {"dirt race": "502" in meta.tags, "turf race": "501" in meta.tags,
            "passive": meta.category == 0,
            "that increase velocity": 27 in self_ab, "that increase acceleration": 31 in self_ab,
            "that recover endurance": RECOVERY in self_ab,
            "that increase navigation": NAVIGATION in self_ab}.get(what, False)


def evolution_bonuses(cands: dict[int, tuple[float, int]], state: RunState, cfg: dict,
                      evos=None, m=None) -> dict[int, tuple[float, str]]:
    """Bonus per skill for unmet "Obtain at least N ... skills" conditions of evolutions the
    trainee can reach: the N still needed go to the best-value-per-SP skills that count
    (`cands`: skill id -> (value, price)), `evolution_value` / N each."""
    m = m or _m()
    c = _cfg(cfg)
    out: dict[int, tuple[float, str]] = {}
    def add(s, v, w):
        v0, w0 = out.get(s, (0.0, ""))
        out[s] = (v0 + v, (w0 + "; " if w0 else "") + w)

    for evo in evos if evos is not None else evolutions(state, m):
        if not evo.unlocked or evo.ready or not evo.fixable():
            continue
        if not evo.base_owned:
            if evo.base not in cands:
                continue
            add(evo.base, c["evolution_value"], f"evolves into {evo.name}"
                + ("" if evo.conditions_met else " (conditions still open)"))
        for g in evo.groups:
            if any(x.met for x in g):
                continue
            for x in g:
                who = [s for s in cands if counts_toward(x.text, s, m)]
                if not who:
                    continue
                need = max(x.total - x.current, 1)
                who.sort(key=lambda s: (-cands[s][0] / max(cands[s][1], 1), cands[s][1]))
                for s in who[:need]:
                    add(s, c["evolution_value"] / need, f"{evo.name}: {x.text} ({x.current}/{x.total})")
                break
    return out


# ---------------------------------------------------------------- the shop

@dataclass
class SkillOption:
    id: int
    name: str
    price: int
    hint: int
    value: float
    needs: list[int] = field(default_factory=list)   # lower tiers bought with it
    why: list[str] = field(default_factory=list)
    total: int = 0                                   # price + the lower tiers it needs (what it really costs)
    need_names: list[str] = field(default_factory=list)
    rating: float = 0.0                              # rating it adds, lower tiers it needs included (gm.rating)
    tt: float = 0.0                                  # TT points per session from its activations (gm.activation)
    tt_score: float = 0.0                            # tt + its rating at the measured rate: the TT objective
    spark: float = 0.0                               # chance it leaves its white spark (gm.spark_rating)
    spark_target: str = ""                           # that spark in the run's preset: must | nice


def held_tiers(state, m):
    """Include prerequisites replaced by a higher tier, even if its hint remains."""
    held = set(state.learned_skills)
    for evolved, rank, _ in m.upgrades.get(state.card_id, ()):
        if evolved in held and (base := _evolution_base(m, state.card_id, rank)):
            held.add(base)
    for sid in tuple(held):
        meta = m.skill_meta.get(sid)
        if meta and meta.group_rate > 1:
            held.update(s for s in m.skill_groups.get(meta.group, ()) if 0 < m.skill_meta[s].group_rate < meta.group_rate)
    return held


def offered(state: RunState, m=None) -> set[int]:
    """Purchasable skills, including the option to remove an existing penalty."""
    m = m or _m()
    out = set()
    tipped = {k for k, v in state.skill_tips.items() if v is not None}
    for grp, ids in m.skill_groups.items():
        for sid in ids:
            meta = m.skill_meta[sid]
            if meta.group_rate > 0 and (meta.group, meta.rarity) in tipped:
                out.add(sid)
    for sid, rank in m.card_skill_set.get(state.card_id, ()):
        if rank <= state.talent_level and sid in m.skill_meta:
            out.add(sid)
    for sid in list(out):                            # a higher tier brings its lower tiers into the shop
        meta = m.skill_meta[sid]
        out.update(s for s in m.skill_groups.get(meta.group, ()) if 0 < m.skill_meta[s].group_rate < meta.group_rate)
    out -= held_tiers(state, m)
    out.update(s for s in state.learned_skills if s in m.skill_meta and m.skill_meta[s].group_rate < 0)
    return {s for s in out if m.skill_cost.get(s)}


def options(state: RunState, cfg: dict, m=None) -> list[SkillOption]:
    m = m or _m()
    held = held_tiers(state, m)
    evos = evolutions(state, m)
    base = {}
    for sid in offered(state, m):
        f, fwhy = fit(sid, state, cfg, m)
        e, ewhy = effect_mult(sid, state, cfg, m)
        base[sid] = (tier_value(sid, cfg, m) * f * e, [ewhy] + ([fwhy] if fwhy else []))
    removals = {s for s in base if m.skill_meta[s].group_rate < 0}
    bonus = evolution_bonuses({s: (v, price(s, state, m)) for s, (v, _w) in base.items() if s not in removals},
                              state, cfg, evos, m)
    names = {s: ("Remove " if s in removals else "") + m.skill_names.get(s, str(s)) for s in base}
    out = []
    for sid, (v, why) in base.items():
        meta = m.skill_meta[sid]
        if sid in bonus:
            v += bonus[sid][0]
            why = why + ["evolution · " + bonus[sid][1]]
        needs = [s for s in m.skill_groups.get(meta.group, ())
                 if (0 < m.skill_meta[s].group_rate < meta.group_rate and s not in held)
                 or (meta.group_rate > 0 and s in removals)]
        p = price(sid, state, m)
        out.append(SkillOption(sid, names[sid], p,
                               hint_level(sid, state, m), round(v, 3), needs, why,
                               p + sum(price(n, state, m) for n in needs),
                               [names.get(n, m.skill_names.get(n, str(n))) for n in needs]))
    if m.skill_grade:
        from . import rating
        steps = rating.option_values(out, state, m)
        for o in out:
            o.rating = round(steps[o.id] + sum(steps.get(n, 0.0) for n in o.needs), 1)
    tt = tt_values(out, state, cfg, m)
    if tt:
        for o in out:
            o.tt = round(tt["act"][o.id] + sum(tt["act"].get(n, 0.0) for n in o.needs))
            o.tt_score = round(tt["score"][o.id] + sum(tt["score"].get(n, 0.0) for n in o.needs))
    return sorted(out, key=lambda o: (-o.value, o.price))


def tt_context(state: RunState, cfg: dict) -> tuple[str, str, str, float]:
    """(TT slot, style, distance, Wit at the end of the run) for the TT objective."""
    from . import activation
    g = _goal(state, cfg)
    distance, style, ground = getattr(g, "distance", "middle"), getattr(g, "style", "senko"), getattr(g, "ground", None)
    wit = float(state.stats.get("wit", 0) or 0)
    try:
        if state.final_phase:
            from .rating import ending_stats
            wit = float(ending_stats(state).get("wit", wit))
        elif state.turn < cal.GM_TURN:
            from . import evaluate as ev
            line = ev.stat_model(state, cfg).lines.get("wit")
            wit = float(line.projected) if line else wit
    except Exception:              # noqa: BLE001
        pass
    return activation.slot_of(distance, ground or "turf"), style, distance, wit


def tt_values(opts, state: RunState, cfg: dict, m=None) -> dict | None:
    """Per option, its TT step (top tier only, like the rating): `act` = points per session from
    activations (x the bonuses), `score` = act + rating x points per rating (gm.activation.rates).
    None without master.mdb's skill triggers."""
    m = m or _m()
    if not m.skill_trigger:
        return None
    from . import activation, rating
    mod = activation.model(m)
    slot, style, distance, wit = tt_context(state, cfg)
    r = activation.rates(cfg)
    def activation_value(s, _level):
        if m.skill_meta[s].group_rate < 0:
            return 0.0  # removing a penalty restores rating, it doesn't award an activation
        return r["per_base_point"] * mod.expected_points(s, slot, style, wit, distance)

    act = rating.option_steps(opts, state, m, activation_value)
    rat = rating.option_values(opts, state, m) if m.skill_grade else {}
    return {"act": act, "score": {k: v + r["points_per_rating"] * rat.get(k, 0.0) for k, v in act.items()},
            "slot": slot, "style": style, "wit": wit, "rates": r}


@dataclass(frozen=True)
class SkillRules:
    """Career preferences. Required tiers can still be upgraded."""
    required: frozenset[int] = frozenset()
    excluded: frozenset[int] = frozenset()

    def reservation(self, opts):
        by = {o.id: o for o in opts}
        if (self.required | self.excluded) - by.keys():
            raise ValueError("The shop changed. Check the latest list.")
        needed = set(self.required)
        for sid in self.required:
            needed.update(by[sid].needs)
        if needed - by.keys():
            raise ValueError("A required prerequisite is unavailable.")
        for sid in needed & self.excluded:
            raise ValueError(f"{by[sid].name} is needed by a required skill. Set one to Auto first.")
        return sum(by[s].price for s in needed)


def plan(state: RunState, cfg: dict, sp: int | None = None, opts=None, m=None,
         values: dict[int, float] | None = None, *, rules: SkillRules = SkillRules()) -> list[SkillOption]:
    """The best set of skills for `sp` SP (default: SP now): per group, buy tiers in order
    (a tier's lower tiers come with it), maximising the total value: each option's `value`,
    or `values[id]` when given (gm.rating.option_values: the rating list).
    A required group has no skip option. An excluded tier blocks every upgrade
    above it. Return no suggested purchases if the requirements exceed the budget."""
    m = m or _m()
    sp = state.skill_pts if sp is None else sp
    opts = opts if opts is not None else options(state, cfg, m)
    if (rules.required or rules.excluded) and rules.reservation(opts) > sp:
        return []
    by = {o.id: o for o in opts}
    groups: dict[int, list[SkillOption]] = {}
    for o in opts:
        groups.setdefault(m.skill_meta[o.id].group, []).append(o)
    choices = []                                     # per group: [(cost, value, [options])]
    for grp, os_ in groups.items():
        chain = sorted(os_, key=lambda o: m.skill_meta[o.id].group_rate)
        required = rules.required.intersection(o.id for o in chain)
        alts, cost, val, picked = [], 0, 0.0, []
        for o in chain:
            if o.id in rules.excluded:
                break
            extra = [by[n] for n in o.needs if n in by and by[n] not in picked]
            if len(extra) != len([n for n in o.needs if n not in {p.id for p in picked}]):
                break                                # a lower tier the shop doesn't offer
            for x in extra + [o]:
                cost += x.price
                val += values.get(x.id, 0.0) if values is not None else x.value
                picked.append(x)
            if not required or required.issubset(x.id for x in picked):
                alts.append((cost, val, list(picked)))
        if alts or required:
            choices.append((bool(required), alts))
    best = {0: (0.0, [])}                            # cost -> (value, picks)
    for required, alts in choices:
        nxt = {} if required else dict(best)
        for c0, (v0, p0) in best.items():
            for c, v, p in alts:
                cc = c0 + c
                if cc <= sp and (required or v > 0) and (cc not in nxt or nxt[cc][0] < v0 + v):
                    nxt[cc] = (v0 + v, p0 + p)
        best = _prune(nxt)
        if not best:
            return []
    _v, picks = max(best.values(), key=lambda t: t[0])
    if values is not None:
        return sorted(picks, key=lambda o: (-values.get(o.id, 0.0), o.price))
    return sorted(picks, key=lambda o: (-o.value, o.price))


PARENT_WEIGHT = {"must": 1.0, "nice": 0.5}   # as the preset rating counts them (web/presets.html)
OTHER_SPARK = 0.02                           # a spark outside the preset: only for SP nothing wanted can use


def spark_tier(meta) -> str:
    return "gold" if meta.rarity == 2 else "double" if meta.group_rate == 2 else "white"


class ParentGoal:
    """The run as a future parent: how much each skill is expected to add to her preset rating
    through its white spark. `cfg["parent_goal"]` (web.app): the preset's name, must and nice
    targets, and the two parents' roster rows. Without a preset every spark counts the same."""

    def __init__(self, cfg: dict, m):
        from . import spark_rating as sr
        g = cfg.get("parent_goal") or {}
        self.m, self.sr, self.name = m, sr, g.get("name")
        self.target = {**dict.fromkeys(g.get("nice") or (), "nice"), **dict.fromkeys(g.get("must") or (), "must")}
        rows = list(g.get("parents") or ())
        self.complete = len(rows) == 2 and all(rows)
        lines = [sr.family(r) if r else [{}] for r in rows]
        self.ancestors = [member for line in lines for member in line]
        self.parents = ([line[0] for line in lines] + [{}, {}])[:2]

    def key(self, sid: int) -> int | None:
        meta = self.m.skill_meta.get(sid)
        return self.m.skill_spark.get(meta.group) if meta is not None and meta.group_rate > 0 else None

    def chance(self, sid: int) -> float:
        key = self.key(sid)
        return 0.0 if key is None else self.sr.spark_chance(spark_tier(self.m.skill_meta[sid]), key, self.ancestors)

    def wanted(self, sid: int) -> str:
        return self.target.get(self.key(sid), "")

    def value(self, sid: int, _level: int = 1) -> float:
        key = self.key(sid)
        if key is None:
            return 0.0
        weight = PARENT_WEIGHT.get(self.target.get(key), OTHER_SPARK) if self.target else 1.0
        return weight * self.chance(sid) * (self.sr.spark_gain(key, self.parents) if self.target else 1.0)

    def outlook(self, state: RunState, picks) -> dict:
        """The white sparks to expect once `picks` are bought, the skills already held included."""
        from . import rating
        top: dict[int, float] = {}
        for sid in rating.with_purchase(rating.held_skills(state), [o.id for o in picks], self.m):
            key = self.key(sid)
            if key is not None:
                top[key] = max(top.get(key, 0.0), self.chance(sid))
        by = {t: [p for k, p in top.items() if self.target.get(k, "") == t] for t in ("must", "nice")}
        return {"must": round(sum(by["must"]), 2), "nice": round(sum(by["nice"]), 2),
                "any_must": round(1 - math.prod(1 - p for p in by["must"]), 3), "all": round(sum(top.values()), 2)}


def _prune(table: dict) -> dict:
    """Keep only entries that beat every cheaper one."""
    out, top = {}, -math.inf
    for c in sorted(table):
        if table[c][0] > top + 1e-9:
            out[c], top = table[c], table[c][0]
    return out


@dataclass
class SkillAdvice:
    sp: int
    sp_end: int
    end_plan: list[SkillOption]
    buy_now: list[SkillOption]
    now_why: str
    evolutions: list[Evolution]
    rating_plan: list[SkillOption] = field(default_factory=list)   # the best rating for sp_end
    options: list[SkillOption] = field(default_factory=list)       # everything the shop offers now
    parent_plan: list[SkillOption] = field(default_factory=list)   # the best preset spark rating as a parent
    parent: dict | None = None                                     # preset, parents known, sparks to expect per list
    objective: str = "activity"                                    # what end_plan maximises: activity | tt
    tt: dict | None = None                                         # TT slot, style, Wit and rates (objective tt)
    rules: SkillRules = SkillRules()
    reserved: int = 0
    automatic: SkillAdvice | None = None                            # baseline for this exact shop


def advise(state: RunState, cfg: dict) -> SkillAdvice | None:
    m = _m()
    if not m.skill_meta:
        return None
    try:
        from . import evaluate as ev
        sp_end = max(ev.stat_model(state, cfg).sp_projected, state.skill_pts)
    except Exception:              # noqa: BLE001
        sp_end = state.skill_pts
    if state.turn >= cal.GM_TURN:
        sp_end = state.skill_pts + (state.ending_sp_left if state.final_phase else 0)
    opts = options(state, cfg, m)
    return _purchase_lists(state, cfg, sp_end, opts, m, SkillRules())


def customize(state, cfg, automatic: SkillAdvice, rules: SkillRules) -> SkillAdvice:
    """Reuse the live shop, prices, and budget when only the user's choices change."""
    if not rules.required and not rules.excluded:
        return automatic
    result = _purchase_lists(state, cfg, automatic.sp_end, automatic.options, _m(), rules)
    result.automatic = automatic
    return result


def _purchase_lists(state, cfg, sp_end, opts, m, rules):
    c = _cfg(cfg)
    reserved = rules.reservation(opts)
    objective, values, tt = "activity", None, None
    if getattr(_goal(state, cfg), "kind", "") == "tt":
        tt = tt_values(opts, state, cfg, m)
        if tt:                       # Team Trials: TT points per session, rating included at its measured rate
            objective, values = "tt", tt["score"]
    worth = (lambda o: o.tt_score) if objective == "tt" else (lambda o: o.value)
    end = plan(state, cfg, sp_end, opts, m, values=values, rules=rules)
    now, why = [], ""
    bn = c["buy_now"]
    next_race = next((t for t in SCENARIO_RACE_TURNS if t >= state.turn), None)
    near_race = next_race is not None and next_race - state.turn <= bn["race_window"]
    ramonu = state.velocity_skills is not None and state.velocity_skills < 5
    if state.turn >= cal.GM_TURN:
        now, why = end, "last chance: spend it all"
    elif near_race or ramonu:
        budget, by = state.skill_pts, {o.id: o for o in opts}
        for o in end:
            if len(now) >= bn["max"] or o in now:
                continue
            speedy = ramonu and o.id in m.velocity_skills
            if (worth(o) <= 0 if objective == "tt" else o.value < bn["min_value"]) and not speedy:
                continue
            if o.hint < bn["min_hint"] and not speedy:
                continue
            lower = [by[n] for n in o.needs if n in by and by[n] not in now]   # a gold / ◎ comes with its lower tiers
            cost = o.price + sum(x.price for x in lower)
            if cost <= budget:
                now.extend(lower + [o])
                budget -= cost
        if now:
            why = (f"before the scenario race on turn {next_race}" if near_race else "Ramonu: velocity skills raise her TE")
    rplan = []
    if m.skill_grade:                # the rating list, live: what rate maxxing would buy with the SP at T78
        from . import rating
        rplan = plan(state, cfg, sp_end, opts, m, values=rating.option_values(opts, state, m), rules=rules)
    pplan, parent = [], None
    if m.skill_spark:                # the parent list: the white sparks the run's preset wants
        from . import rating
        goal = ParentGoal(cfg, m)
        if not rules.required and not rules.excluded:   # edits reuse the annotated automatic shop
            for o in opts:
                o.spark, o.spark_target = goal.chance(o.id), goal.wanted(o.id)
        pplan = plan(state, cfg, sp_end, opts, m, values=rating.option_steps(opts, state, m, goal.value), rules=rules)
        parent = {"preset": goal.name if goal.target else None, "complete": goal.complete,
                  "sparks": {"goal": goal.outlook(state, end), "rating": goal.outlook(state, rplan),
                             "parent": goal.outlook(state, pplan)}}
    tt_info = None if tt is None else {k: tt[k] for k in ("slot", "style", "wit", "rates")}
    return SkillAdvice(state.skill_pts, sp_end, end, now, why, evolutions(state, m), rplan, opts,
                       pplan, parent, objective, tt_info, rules, reserved)
