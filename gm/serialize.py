"""Advice -> JSON-safe dict for the live panel (and anything else that wants JSON)."""
from __future__ import annotations

from . import calendar as cal
from . import decisions, evolution, plain, viability
from .evaluate import Advice, Recommendation
from .events import event_dict
from .mechanics import (
    GODDESS_NAME, TREE_SIZE, Color, Crystal, Fragment,
    colour_decides_slot, crystal_bonus, tree_flat_bonus,
)
from .pacing import pressure
from .plan import load_plan
from .state import APTITUDE_KEYS, APTITUDE_LETTERS, STATS, Command, RunState
from .targets import StatModel, builds_of, preset, run_key, event_variants, pvp_events

MOOD_LABELS = {1: "awful", 2: "bad", 3: "normal", 4: "good", 5: "great"}
COLORS = [Color.BLUE, Color.RED, Color.YELLOW]


def _frag(f: Fragment | None) -> dict | None:
    return None if f is None else {"color": f.color.value, "type": f.type.value}


def _icon(cmd: Command) -> dict | None:
    if not cmd.fragment:
        return None
    count = 2 if cmd.objective else cmd.fragment.count
    return {"color": cmd.fragment.color.value, "type": cmd.fragment.type.value,
            "count": count, "x2": count >= 2}


def tree_dict(state: RunState, probs: dict[Color, float]) -> dict:
    """The 8-slot tree as fragments -> crystals -> merged -> Wisdom.

    Colours follow the left-child rule. Crystal types come from the packet when
    known (`state.crystals`); otherwise the left fragment's type is shown as a
    guess (it wins ~80%).
    """
    slots = [state.tree[i] if i < len(state.tree) else None for i in range(TREE_SIZE)]
    frags = [{"slot": i + 1, "anchor": colour_decides_slot(i), "next": i == len(state.tree),
              **({"filled": True, **_frag(f)} if f else {"filled": False})}
             for i, f in enumerate(slots)]

    crystals = []
    for i in range(TREE_SIZE // 2):
        left, right = slots[2 * i], slots[2 * i + 1]
        known: Crystal | None = state.crystals[i] if i < len(state.crystals) else None
        if left and right:
            crystals.append({"formed": True, "color": left.color.value,
                             "type": (known.type if known else left.type).value,
                             "type_guess": known is None,
                             "bonus": known.bonus if known else crystal_bonus(left.color, right.color)})
        else:
            crystals.append({"formed": False, "color": left.color.value if left else None})

    merged = []
    for i in range(2):
        a, b = crystals[2 * i], crystals[2 * i + 1]
        anchor = slots[4 * i]
        if a["formed"] and b["formed"]:
            merged.append({"formed": True, "color": a["color"], "type": a["type"], "type_guess": True,
                           "bonus": crystal_bonus(Color(a["color"]), Color(b["color"]))})
        else:
            merged.append({"formed": False, "color": anchor.color.value if anchor else None})

    flat = tree_flat_bonus(state.tree, state.crystals)
    return {
        "filled": len(state.tree),
        "size": TREE_SIZE,
        "fragments": frags,
        "crystals": crystals,
        "merged": merged,
        "wisdom": {"ready": state.wisdom_ready or len(state.tree) >= TREE_SIZE,
                   "probs": {c.value: round(probs.get(c, 0.0), 4) for c in COLORS}},
        "flat_bonus": {t.value: v for t, v in flat.items() if v},
    }


def goddess_dict(state: RunState, cfg: dict) -> list[dict]:
    plan = load_plan(cfg)
    out = []
    for c in COLORS:
        have = state.goddess_levels.get(c, 0)
        mine = [m for m in plan if m.color == c]
        nxt = next((m for m in mine if have < m.level), None)
        entry = {"color": c.value, "name": GODDESS_NAME[c], "level": have,
                 "plan_final": max((m.level for m in mine), default=0), "next": None, "status": "done"}
        if nxt:
            left = nxt.by_turn - state.turn
            entry["next"] = {"level": nxt.level, "by_turn": nxt.by_turn, "turns_left": left}
            entry["status"] = "overdue" if left < 0 else ("due" if left <= 4 else "ok")
        out.append(entry)
    return out


def action_dict(rank: int, r: Recommendation) -> dict:
    c = r.command
    return {
        "rank": rank,
        "id": c.id,
        "label": r.label,                                   # "absorb red + race", "hold + wit", "speed"
        "absorb": r.absorb.value if r.absorb else None,
        "hold": r.hold,
        "kind": c.kind,
        "note": c.note,
        "objective": c.objective,
        "score": r.score,
        "breakdown": dict(r.breakdown),
        "reasons": list(r.reasons),
        "gains": {s: v for s, v in c.gains.items() if v},
        "sp": c.sp,
        "energy": c.energy,
        "fail_rate": round(c.fail_rate, 4),
        "fragment": _icon(c),
        "supports": [{"card_id": s.card_id, "bond": s.bond, "card_type": s.card_type,
                      "friendship": s.is_friendship, "hint": s.has_hint, "ancestors": s.is_ancestors}
                     for s in c.supports],
    }


def _board(state: RunState, advice: Advice, cfg: dict) -> tuple[dict | None, list[dict]]:
    summary = plain.summary(state, advice.ranked)
    actions = [action_dict(i, r) for i, r in enumerate(advice.ranked, 1)]
    if not summary or advice.race_result or advice.event or state.final_phase:
        return summary, actions
    if summary["confidence"]["level"] == "close":
        race = advice.races[0] if advice.races else None
        summary["comparison"] = decisions.comparison(state, advice.ranked, cfg, race)
    for action, rec in zip(actions, advice.ranked):
        if not action["fragment"]:
            continue
        after = decisions.preview(state, rec, cfg)
        if after is None:
            action["fragment"] = None
            continue
        projected = tree_dict(*after)
        # Predicted crystals have unknown types. Only the live tree reports a
        # flat training bonus, including crystals the game actually awarded.
        del projected["flat_bonus"]
        added = projected["filled"] - len(state.tree)
        action["fragment"].update(count=added, x2=added > 1)
        action["preview"] = projected
    return summary, actions


def targets_dict(state: RunState, m: StatModel, cfg: dict) -> dict:
    """Targets strip + editor data: per-stat value / target / cap / projection / pace."""
    t = m.targets
    builds = builds_of(cfg)
    return {
        "build": t.build,
        "source": t.source,                    # override | character | suggestion | config
        "reason": t.reason,
        "sp": {"value": m.sp_value, "target": m.sp_target_left, "budget": t.sp, "spent": m.sp_spent,
               "projected": m.sp_projected, "weight_mult": m.sp_mult},
        "clamped": list(t.clamped),
        "suggestion": None if not t.suggestion else {
            "build": t.suggestion.build, "distance": t.suggestion.distance, "reason": t.suggestion.reason,
            "stats": {s: min(builds[t.suggestion.build].get(s, 0), state.cap(s)) for s in STATS},
            "sp": builds[t.suggestion.build].get("sp")},
        "presets": {name: {k: v for k, v in b.items() if k in STATS or k == "sp"} for name, b in builds.items()},
        "aptitudes": {k: APTITUDE_LETTERS.get(state.aptitudes[k], "?") for k in APTITUDE_KEYS if state.aptitudes.get(k)},
        "run_key": run_key(state),
        "chara_id": state.chara_id,
        "chara_name": state.chara_name,
        "curve": m.curve_source,
        "goal": None if not t.goal else {
            "type": t.goal.kind, "distance": t.goal.distance, "style": t.goal.style,
            "reason": t.goal.reason, "picked": t.goal.picked, "event": t.goal.event, "variant": t.goal.variant},
        "events": [{"key": e["key"], "name": e.get("name", e["key"]), "distance": e.get("distance"),
                    "length": e.get("length"), "track": e.get("track"), "style_ranking": e.get("style_ranking", ""),
                    "variants": event_variants(e)} for e in pvp_events(cfg).values()],
    }


def advice_to_dict(state: RunState, advice: Advice, cfg: dict | None = None) -> dict:
    """Everything the panel shows, as plain JSON types. `cfg` adds stat targets and plan levels."""
    p = advice.pace
    m = advice.stats
    shop = skills_dict(advice.skills, state)
    if shop is not None and cfg and cfg.get("parent_goal"):
        from .skill_targets import track
        shop["targets"] = track(state, _master(), cfg["parent_goal"], advice.skills.options)
    targets = m.targets.stats if m else (preset(cfg, cfg.get("build"))[1] if cfg else {})
    lines = m.lines if m else {}
    summary, actions = _board(state, advice, cfg or {})
    out = {
        "turn": state.turn,
        "turn_label": advice.turn_label,
        "year": cal.year(state.turn),
        "summer": cal.is_summer(state.turn),
        "last_turn": cal.LAST_TURN,
        "stats": [{"stat": s, "value": state.stats.get(s, 0), "target": targets.get(s), "cap": state.cap(s),
                   **({"projected": lines[s].projected, "gain_left": lines[s].gain_left, "ref_now": lines[s].ref_now,
                       "pace": lines[s].pace, "gap": lines[s].projected - lines[s].target,
                       "weight": round(m.weight(s), 3)} if s in lines else {})}
                  for s in STATS],
        "targets": targets_dict(state, m, cfg) if (m and cfg) else None,
        "energy": state.energy,
        "max_energy": state.max_energy,
        "successful_training": state.successful_training if state.race_result is None else None,
        "failed_training": state.failed_training if state.race_result is None else None,
        "activated_wisdom": state.activated_wisdom.value if state.activated_wisdom and state.race_result is None else None,
        "mood": state.mood,
        "race_bonus": state.race_bonus,
        "fan_bonus": state.fan_bonus,
        "velocity_skills": state.velocity_skills,
        "mood_label": MOOD_LABELS.get(state.mood, str(state.mood)),
        "skill_pts": state.skill_pts,
        "fans": state.fans,
        "bursts_done": state.total_bursts,
        "bursts_lower_bound": state.bursts_lower_bound,
        "year_start_bursts": state.year_start_bursts,
        "goddess": goddess_dict(state, cfg) if cfg else
                   [{"color": c.value, "name": GODDESS_NAME[c], "level": state.goddess_levels.get(c, 0)} for c in COLORS],
        "goddess_outings": None if state.goddess_outings_done is None else {
            "done": state.goddess_outings_done, "total": 5, "open": state.goddess_outing_open,
            "pick": state.goddess_outing_pick.value if state.goddess_outing_pick else None},
        "plan_status": list(advice.plan_status),
        "tree": tree_dict(state, advice.wisdom_probs),
        "wisdom_probs": {c.value: round(advice.wisdom_probs.get(c, 0.0), 4) for c in COLORS},
        "target": {"color": advice.target_color.value if advice.target_color else None,
                   "reason": advice.target_reason},
        "pace": {
            "deadline": p.deadline,
            "deadline_label": cal.label(p.deadline) if p.deadline else None,
            "full_by": p.deadline - 1 if p.deadline else None,   # the tree must be full by the end of this turn
            "deadline_reason": p.deadline_reason,
            "red_tree": p.red_tree,
            "slack": p.slack,
            "min_doubles": p.min_doubles,
            "extra_needed": p.extra_needed,
            "doubles_possible": p.deadline is None or p.min_doubles is not None,
            "bursts_vs_target": p.bursts_vs_target,
            "burst_deficit": p.burst_deficit,
            "pressure": round(pressure(p), 2),
        },
        "absorb": advice.absorb,
        "ancestors_pick": advice.ancestors_pick,
        "reminders": list(advice.reminders),
        "database_problem": _master().problem(),      # "" when master.mdb was read
        "chains": state.chains,
        "chain_run": state.start_time or state.run_id,
        "races": [{"program": r.program, "name": r.name, "grade": r.grade, "distance": r.distance,
                   "ground": r.ground, "fit": round(r.fit, 2), "value": r.value, "reasons": r.reasons}
                  for r in advice.races],
        "race_result": None if advice.race_result is None else {
            "program": advice.race_result[0].program, "finish": advice.race_result[0].finish,
            "runners": advice.race_result[0].runners,
            "retry": None if advice.race_result[1] is None else advice.race_result[1][0],
            "why": None if advice.race_result[1] is None else advice.race_result[1][1]},
        "skills": shop,
        "career_check": viability.assess(state, m, shop),
        "rating": rating_dict(state, advice),
        "final": final_dict(state, advice),
        "event": event_dict(advice.event) if advice.event is not None else None,
        "plan": advice.plan,                  # the next turns after actions[0] (gm.planner.outline)
        "plain": summary,
        "actions": actions,
        "disabled": [c.id for c in state.commands if not c.enabled],
    }
    return out


def _skill(o) -> dict:
    return {"id": o.id, "name": o.name, "price": o.price, "total": o.total or o.price, "hint": o.hint,
            "value": round(o.value, 2), "needs": list(o.needs), "need_names": list(o.need_names),
            "why": [w for w in o.why if w], "rating": round(getattr(o, "rating", 0.0)),
            "tt": round(getattr(o, "tt", 0.0)), "tt_score": round(getattr(o, "tt_score", 0.0)),
            "spark": round(getattr(o, "spark", 0.0), 3), "spark_target": getattr(o, "spark_target", "")}


def _skill_list(picks) -> list[dict]:
    """A buy list in the game's own skill order (disp_order), so rows keep their place between
    updates and match the shop. The lists themselves come sorted by value (gm.skills.plan)."""
    meta = _master().skill_meta
    return [_skill(o) for o in sorted(picks, key=lambda o: (meta[o.id].order if o.id in meta else 0, o.id))]


def tt_total(picks) -> int:
    """TT points per session of a list: each option's tt_score already holds the lower tiers it
    needs, so only the top of each chain counts."""
    ids = {o.id for o in picks}
    under = {n for o in picks for n in o.needs if n in ids}
    return round(sum(o.tt_score for o in picks if o.id not in under))


def _master():
    from .parse import default_master
    return default_master()


def _rating_gain(picks) -> float:
    ids = {o.id for o in picks}
    under = {n for o in picks for n in o.needs if n in ids}
    return sum(o.rating for o in picks if o.id not in under)


def rating_dict(state: RunState, advice: Advice) -> dict | None:
    """The trainee's rating now (gm.rating), its grade band, and where it ends at T78: the
    projected stats plus the end-of-run skill list. None without master.mdb's skill values."""
    from . import rating
    m = _master()
    now = rating.breakdown(rating.chara_of(state), m)
    if now is None:
        return None
    proj = None
    sm, k = advice.stats, advice.skills
    if sm is not None and state.turn < cal.GM_TURN and (not k or k.reserved <= k.sp_end):
        stats = {s: min(sm.lines[s].projected, state.cap(s)) if s in sm.lines else state.stats.get(s, 0)
                 for s in STATS}
        held = rating.with_purchase(rating.held_skills(state), [o.id for o in k.end_plan] if k else (), m)
        b = rating.breakdown(rating.chara_of(state, stats, held), m)
        proj = {"score": b["score"], "grade": b["grade"]}
    return {**now, "projected": proj}


def final_dict(state: RunState, advice: Advice) -> dict | None:
    """The final phase (the GM race is run): the rating now, and two buy lists for the SP the
    trainee will have once the ending events are done: the run's activity and the rating."""
    k = advice.skills
    if not state.final_phase or k is None:
        return None
    from . import rating
    m = _master()
    now = rating.breakdown(rating.chara_of(state), m)
    if now is None:
        return None
    held = rating.held_skills(state)

    chara = rating.chara_of(state)

    def evolutions(owned) -> list[dict]:
        """The evolutions the pick after the buys can take, with `owned` held: their rating step."""
        out = []
        for e in k.evolutions:
            if e.unlocked and e.conditions_met and (e.base is None or e.base in owned):
                base = rating.skill_points(e.base, owned.get(e.base, 1), chara, m) if e.base in owned else 0.0
                out.append({"name": e.name, "base": e.base_name,
                            "rating": round(rating.skill_points(e.skill, 1, chara, m) - base)})
        return out

    end_stats = rating.ending_stats(state)       # what the ending events still add

    def after(picks) -> dict:
        owned = rating.with_purchase(held, [o.id for o in picks], m)
        b = rating.breakdown(rating.chara_of(state, end_stats, owned), m)
        cost = sum(o.price for o in picks)
        evos = evolutions(owned)
        out = {"skills": _skill_list(picks), "cost": cost, "value": round(sum(o.value for o in picks), 1),
               "tt": tt_total(picks) if k.objective == "tt" else None,
               **{x: b[x] for x in ("score", "grade", "next_grade", "to_next")}}
        if evos:
            e = rating.band(b["score"] + sum(x["rating"] for x in evos), m)
            out["evolutions"] = evos
            out["with_evolutions"] = {"score": e["score"], "grade": e["grade"]}
        # the cheapest skill left out of the list that would cross the next grade on its own
        taken = {o.id for o in picks} | {n for o in picks for n in o.needs}
        if b["to_next"] and k.reserved <= k.sp_end:
            hit = []
            for o in k.options:
                if o.id in taken or o.id in k.rules.excluded or k.rules.excluded.intersection(o.needs):
                    continue
                # When upgrading a tier in the list, only count the extra cost and rating.
                lower = [p for p in picks if p.id in o.needs]
                gain = o.rating - _rating_gain(lower)
                if gain >= b["to_next"]:
                    hit.append(((o.total or o.price) - sum(p.price for p in lower), -gain, o.name))
            if hit:
                c, negative, name = min(hit)
                out["boundary"] = {"name": name, "cost": c, "rating": round(-negative), "grade": b["next_grade"],
                                   "fits": c <= k.sp_end - cost, "short": max(0, c - (k.sp_end - cost))}
        return out

    goal = None
    t = advice.stats.targets if advice.stats is not None else None
    if t is not None and t.goal is not None:
        g = t.goal
        goal = (g.event.upper() + (f" {g.variant}" if g.variant else "")) if g.event else g.kind.upper()
        goal += f" · {g.distance} · {g.style}"
    stats_gain = rating.breakdown(rating.chara_of(state, end_stats), m)["score"] - now["score"]
    return {"sp": state.skill_pts, "sp_coming": state.ending_sp_left, "sp_total": k.sp_end,
            "stats_coming": state.ending_stats_left, "stats_rating_coming": stats_gain,
            "now": now, "goal": goal, "objective": k.objective, "activity": after(k.end_plan),
            "rating": after(k.rating_plan), "parent": after(k.parent_plan) if k.parent else None,
            "parent_info": k.parent}


def _plan_changes(a, state=None):
    """Compare with the automatic lists at the same prices and SP, not the last turn."""
    base = a.automatic
    if not base or a.reserved > a.sp_end:
        return {}
    # Mid-career, the lists show rounded rating gains. At the final shop the displayed
    # score includes owned skills, whose fractional aptitude bonuses affect rounding.
    final = state is not None and state.final_phase and bool(_master().skill_grade)
    if final:
        from . import rating
        m = _master()
        held, stats = rating.held_skills(state), rating.ending_stats(state)

    def score(picks):
        if not final:
            return round(_rating_gain(picks))
        owned = rating.with_purchase(held, [o.id for o in picks], m)
        return rating.breakdown(rating.chara_of(state, stats, owned), m)["score"]

    def expected(parent, tab):
        counts = parent["sparks"][tab]
        return counts["must"] + counts["nice"] if parent["preset"] else counts["all"]

    changes = {}
    for tab, key in (("goal", "end_plan"), ("rating", "rating_plan"), ("parent", "parent_plan")):
        current, previous = getattr(a, key), getattr(base, key)
        change = {"rating": score(current) - score(previous)}
        if a.tt:
            change["tt"] = tt_total(current) - tt_total(previous)
        if a.parent:
            change["sparks"] = round(expected(a.parent, tab) - expected(base.parent, tab), 2)
        changes[tab] = change
    return changes


def skills_dict(a, state=None) -> dict | None:
    """Milestone 7: the skill shop advice (gm.skills.SkillAdvice)."""
    if a is None:
        return None
    checks = evolution.assess(state, a, _master()) if state else []
    return {
        "sp": a.sp, "sp_end": a.sp_end, "objective": a.objective,
        "options": _skill_list(a.options),
        "required": sorted(a.rules.required), "excluded": sorted(a.rules.excluded),
        "reserved": a.reserved, "short": max(0, a.reserved - a.sp_end), "changes": _plan_changes(a, state),
        "rating_available": bool(_master().skill_grade),
        "tt": None if not a.tt else {"slot": a.tt["slot"], "style": a.tt["style"], "wit": round(a.tt["wit"]),
                                     "per_base_point": round(a.tt["rates"]["per_base_point"], 2),
                                     "points_per_rating": round(a.tt["rates"]["points_per_rating"], 2),
                                     "source": a.tt["rates"]["source"], "plan_points": tt_total(a.end_plan),
                                     "rating_plan_points": tt_total(a.rating_plan)},
        "plan": _skill_list(a.end_plan), "plan_cost": sum(o.price for o in a.end_plan),
        "rating_plan": _skill_list(a.rating_plan), "rating_plan_cost": sum(o.price for o in a.rating_plan),
        "rating_plan_gain": None if not a.rating_plan else round(_rating_gain(a.rating_plan)),
        "parent_plan": _skill_list(a.parent_plan), "parent_plan_cost": sum(o.price for o in a.parent_plan),
        "parent_plan_gain": round(_rating_gain(a.parent_plan)), "parent": a.parent,
        "plan_rating_gain": None if not a.end_plan else round(_rating_gain(a.end_plan)),
        "now": _skill_list(a.buy_now), "now_why": a.now_why,
        "evolutions": [{"name": e.name, "rank": e.rank, "base": e.base_name, "base_owned": e.base_owned,
                        "unlocked": e.unlocked, "ready": e.ready,
                        "check": vars(checks[i]) if checks else None,
                        "groups": [[{"text": c.text, "current": c.current, "total": c.total, "met": c.met}
                                    for c in g] for g in e.groups]}
                       for i, e in enumerate(a.evolutions)],
    }
