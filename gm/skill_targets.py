"""Preset progress and known ways of obtaining hints, independent of buy-list preferences."""
from __future__ import annotations

import re

from . import calendar, chain_value, events
from .skills import held_tiers


def _name(master, cid):
    return re.sub(r"^\[[^\]]*\]\s*", "", events.clean(master.card_names.get(cid, ""))) or str(cid)


def _chain_hints(master, deck, state=None):
    """Known hint groups in unplayed steps, from recorded rewards and choice previews."""
    progress = {r["card"]: r for r in state.chains} if state else {}
    result = {}
    for cid in deck:
        row = progress.get(cid, {})
        if row.get("status") in ("complete", "dropped"):
            continue
        for story, (step, _) in master.support_chains.get(cid, {}).items():
            if step < row.get("step", 0) or (step == row.get("step") and row.get("status") != "now"):
                continue
            if state and state.turn >= calendar.SWBC_TURN and not (state.event and state.event.story_id == story):
                continue
            hints = result.setdefault(cid, set())
            for key, amount in chain_value.rewards().get(str(story), {}).items():
                if "/" in key and amount > 0:
                    hints.add(tuple(map(int, key.split("/"))))
            entry = events.default_table().lookup(story) or {}
            for choice in entry.get("choices") or ():
                for gain in events.gains(choice):
                    if gain.get("display_id") == 6:
                        hints.add(master.skill_group.get(gain.get("effect_value_0")))
    return result


def _chain_matches(hints, group, rarity):
    # A rare hint makes its white prerequisite available as well.
    return (group, rarity) in hints or (rarity == 1 and (group, 2) in hints)


def setup_coverage(master, trainee, deck, complete, must):
    """Flag gaps in a known lineup. A smoothed event probability is not a known source."""
    if (not complete or len(set(deck)) != 6 or not all(c in master.cards for c in deck)
            or not master.card_hint_skills or trainee not in master.card_skill_set):
        return None
    own = {master.skill_meta[s].group for s, _ in master.card_skill_set[trainee] if s in master.skill_meta}
    chains = _chain_hints(master, deck)
    gaps = []
    for row in must:
        meta = master.skill_meta.get(row["sid"])
        if not meta or row["support"] or row["carriers"] or meta.group in own:
            continue
        if not any(_chain_matches(h, meta.group, meta.rarity) for h in chains.values()):
            gaps.append(row["sid"])
    return gaps


def known_family(parents):
    """Two identified parents with both grandparents on each side."""
    return len(parents) == 2 and all(
        p and p.get("card_id") and
        {g.get("position_id") for g in p.get("succession_chara_array", ()) if g.get("card_id")} == {10, 20}
        for p in parents)


def _family(master, parents):
    """Match both regular and enhanced factors, including extensions on the two parents."""
    hints = set()
    for parent in parents:
        if not parent:
            continue
        gps = parent.get("succession_chara_array", ())
        for source in (parent, *gps):
            for factor in source.get("factor_info_array", ()):
                key = factor["factor_id"] // 100 - 20000
                hints.add(master.spark_skills.get(key))
        for factor in parent.get("factor_extend_array", ()):
            hints.add(master.spark_skills.get(factor["factor_id"] // 100 - 20000))
    return hints, known_family(parents)


def rolls_left(state):
    """Include today's unfinished roll, never an already resolved inspiration."""
    if state.final_phase:
        return 0
    return sum(state.turn < t or (state.turn == t and state.inspiration_active and state.inspirations.get(t) is None)
               for t in (31, 55))


def track(state, master, goal, options):
    """One row per target skill. A gold or double counts for the underlying white once."""
    if not goal or not any(goal.get(k) for k in ("must", "nice", "watch")):
        return None
    deck = state.deck_cards
    training = state.turn < calendar.GM_TURN and not state.final_phase
    deck_known = len(deck) == 6 and all(c in master.cards for c in deck) and bool(master.card_hint_skills)
    family, family_known = _family(master, goal.get("parents") or ())
    rolls = rolls_left(state)
    chains = _chain_hints(master, deck, state) if training else {}
    held = held_tiers(state, master)
    shop = {o.id: o for o in options}
    rows, seen = [], set()
    unmapped = 0
    for priority in ("must", "nice", "watch"):
        for key in goal.get(priority) or ():
            sid = key if priority == "watch" else master.spark_skills.get(key)
            meta = master.skill_meta.get(sid)
            if not meta:
                unmapped += 1
                continue
            if sid in seen:
                continue
            seen.add(sid)
            hint = state.skill_tips.get((meta.group, meta.rarity), 0)
            status = ("learned" if sid in held else "hinted" if hint and sid in shop
                      else "available" if sid in shop else "missing")
            cards, steps = [], []
            if status == "missing" and training:
                cards = [dict(id=c, name=_name(master, c)) for c in deck
                         if any(master.skill_group.get(s) == (meta.group, meta.rarity)
                                for s in master.card_hint_skills.get(c, ()))]
                steps = [dict(id=c, name=_name(master, c)) for c, hints in chains.items()
                         if _chain_matches(hints, meta.group, meta.rarity)]
            rows.append(dict(id=sid, name=master.skill_names.get(sid, str(sid)), priority=priority,
                             status=status, hint=hint, cards=cards, chains=steps,
                             inspirations=rolls if sid in family and status == "missing" else 0))
    return dict(preset=goal.get("name"), rows=rows, unmapped=unmapped,
                incomplete=training and (not deck_known or (rolls > 0 and not family_known)),
                training=training)
