"""Paired continuations from the first observed policy split on recorded GM boards."""
import argparse
import json
import random
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
from copy import copy
from dataclasses import replace
from functools import lru_cache
from statistics import mean, median
from unittest.mock import patch

from gm import dates, evaluate as ev, mechanics as mech, rating
from gm.io import load_config
from gm.mechanics import Color, Crystal, Fragment, FragType
from gm.parse import default_master
from gm.state import STATS, Command, FragmentIcon
from tools import runner_benchmark as rb, runner_quality as q
from tools.rollout_capture import OUT, cohort, load_tape
from tools.runner_targets import Saved

RED, BLUE, YELLOW = Color.RED, Color.BLUE, Color.YELLOW
ANCHORS = (24, 48, 72, 78)
CHANNELS = (*STATS, "sp", "en")


def split(r):
    """First *observable* live difference. Never move a split forward to evade a gap."""
    return next((t for t, x in sorted(r["turns"].items())
                 if rb.classify(x) not in ("same", "unobserved refresh", "missing")), None)


def random_stream(seed, t, channel):
    # Draw independently by turn and purpose. An extra draw cannot desync later turns.
    return random.Random(f"{seed}/{t}/{channel}")


def stat_score(stats):
    return sum(rating.stat_points(v) for v in stats.values())


def gross(x):
    return x["sp"] + (x["rating"] - stat_score(x["stats"])) / 2


def red_extra(t):
    return {24: (36, 48), 48: (48, 60), 72: (48, 60), 78: (30, 26)}.get(t, (0, 0))


def collect(runs):
    """Estimate background events after removing visible rewards and year-end Red."""
    effects = defaultdict(list)
    for i, r in runs.items():
        days = r["turns"]
        for t, x in days.items():
            b = x.get("post", x)
            if t == 78:
                f = r["finish"]
                stats = [f["stats"][k] - x["stats"][k] for k in STATS]
                sp = (f["rating"] - stat_score(f["stats"])) / 2 - gross(x)
                en, kind = 0, "finish"
            elif t + 1 in days:
                y = days[t + 1]
                stats = [y["stats"][k] - b["stats"][k] for k in STATS]
                sp = gross(y) - gross(b)
                en = y["energy"] - b["energy"]
                if x["action"] == "race":
                    kind = "race" if x["objective"] else "optional"
                elif x["action"] in b["trains"] and x["pop"] != "blue":
                    c = b["trains"][x["action"]]
                    if c["fail"] and sum(stats) < sum(c["g"].values()):
                        continue
                    kind = "background"
                    stats = [max(0, v - c["g"].get(k, 0)) for k, v in zip(STATS, stats)]
                    sp -= c["sp"]
                    en -= c["en"]
                else:
                    continue
            else:
                continue
            if x["pop"] == "red":
                ds, dp = red_extra(t)
                stats = [v - ds / 5 for v in stats]
                sp -= dp
            effects[kind, t].append((i, (*stats, sp, en)))
    return effects


def environment(effects, exclude):
    result = {}
    for key, entries in effects.items():
        rows = [v for i, v in entries if i != exclude]
        if rows:
            # At the finish, a few players skip the shop entirely.
            fn = median if key[0] == "finish" else mean
            result[key] = dict(zip(CHANNELS, map(fn, zip(*rows))))
    for kind in ("race", "optional", "background"):
        fallback = [v for (k, t), v in result.items() if k == kind and t not in ANCHORS]
        result[kind, 0] = {k: median(v[k] for v in fallback) for k in CHANNELS}
    return result


def event(env, t, kind, red):
    v = Counter(env.get((kind, t), env.get((kind, 0), {})))
    if red:
        ds, dp = red_extra(t)
        v.update({k: ds / 5 for k in STATS})
        v["sp"] += dp
    return v


def add_shard(s, frag, rng):
    n = len(s.tree)
    if n >= 8:
        return
    s.tree.append(frag)
    if n % 2:
        left = s.tree[-2]
        def merge(a, b):
            kind = a.type if rng.random() < mech.TYPE_LEFT_PROB else b.type
            return Crystal(a.color, kind, mech.crystal_bonus(a.color, b.color))
        s.crystals.append(merge(left, frag))
        if n in (3, 7):
            s.crystals.append(merge(*s.crystals[-2:]))
    if n == 7:
        choices = list(mech.wisdom_color_from_full(s.tree_colors))
        s.wisdom_ready = True
        s.wisdom_color = rng.choice(choices)


def fail(c, energy, previous):
    if previous == energy:
        return c.fail_rate
    zero = 33 if c.id == "wit" else 50
    # Retain the facility-specific adjustment where the original risk was visible.
    cutoff = previous + c.fail_rate / .022 if 0 < c.fail_rate < 1 else zero
    return min(1., max(0., round((cutoff - energy) * .022, 2)))


def bonus(s):
    return mech.tree_flat_bonus(s.tree, s.crystals)


def new_board(s, original, seed, active=None, old_bonus=None):
    """Keep the original support layout. Reprice the previews under the new state."""
    t = s.turn
    before = bonus(original)
    after = bonus(s)
    if old_bonus is not None:
        before, after = old_bonus
    total = lambda levels: 100 + sum(mech.TRAINING_BONUS_PCT[n] for n in levels.values())
    level = total(s.goddess_levels) / total(original.goddess_levels)
    mood = (1 + .05 * (s.mood - 3)) / (1 + .05 * (original.mood - 3))
    discount = mech.ARABIAN_ENERGY_DISCOUNT_PCT
    ratio = (100 - discount[s.goddess_levels[RED]]) / (100 - discount[original.goddess_levels[RED]])
    passion = ev.PURE_PASSION in s.conditions
    commands = []
    for c in original.commands:
        if c.id == "outing:goddess" and (not s.goddess_outing_open or s.goddess_outings_done == 5):
            continue
        rng = random_stream(seed, t, c.id)
        supports = []
        for a in c.supports:
            bond = s.deck_cards.get(a.card_id, a.bond)
            supports.append(replace(a, bond=bond,
                                    is_friendship=not a.is_friend and bond >= 80 and a.card_type == c.id,
                                    has_hint=a.has_hint or (active == BLUE and not a.is_friend)))
        icon = c.fragment
        if s.wisdom_ready or s.absorbed_this_turn:
            icon = None
        elif icon is None and t >= 3:
            icon = FragmentIcon(rng.choice(list(Color)), rng.choice(list(FragType)), 1 + int(rng.random() < .25))
        if c.kind != "train":
            commands.append(replace(c, fragment=icon))
            continue
        group = any(a.is_ancestors for a in supports)
        old_friends = sum(a.is_friendship for a in c.supports) + int(group and ev.PURE_PASSION in original.conditions)
        friends = sum(a.is_friendship for a in supports) + int(group and passion)
        if icon and c.id != "wit" and (old_friends != friends or not c.fragment):
            icon = replace(icon, count=2 if friends else 1)
        if active == YELLOW:
            friends = sum(not a.is_friend for a in supports) + int(group and passion)
        factor = 1.24 ** (friends - old_friends) * level * mood
        boost = {1: 14, 2: 14, 3: 13, 4: 9, 5: 5}.get(c.level, 10) if active == RED else 0
        gains = {k: max(0, round((v - before[k]) * factor + after[k] + boost / max(1, len(c.gains))))
                 for k, v in c.gains.items()}
        sp = max(0, round((c.sp - before["skill_pts"]) * factor + after["skill_pts"]))
        en = round(c.energy * ratio) if c.energy < 0 else c.energy
        commands.append(replace(c, gains=gains, sp=sp, energy=en, supports=supports,
                                fragment=icon, fail_rate=fail(c, s.energy, original.energy)))
    s.commands = commands
    s.sp_bonus_on_board = 0 if s.absorbed_this_turn else after["skill_pts"]


def activate(s, original, refreshed, seed, first):
    color = s.wisdom_color
    if first and refreshed and refreshed.activated_wisdom == color:
        return copy(refreshed)
    spent = bonus(s)
    s.goddess_levels = dict(s.goddess_levels)
    s.bursts_done = s.total_bursts + 1
    s.goddess_levels[color] = min(5, s.goddess_levels[color] + 1)
    if color == RED:
        s.energy, s.mood = min(s.max_energy, s.energy + 50), 5
    s.tree, s.crystals = [], []
    s.wisdom_color, s.wisdom_ready = None, False
    s.absorbed_this_turn, s.activated_wisdom = True, color
    s.blue_bonus = {k.value: v for k, v in spent.items()} if color == BLUE else {}
    if refreshed and refreshed.activated_wisdom == color:
        new_board(s, refreshed, seed, old_bonus=(bonus(original), spent))
    else:
        new_board(s, original, seed, active=color, old_bonus=(bonus(original), spent))
    return s

def advance(s, c, target, env, seed, passion_until, baseline=False):
    """Apply one action and resolve the environment. The two policies share these rules."""
    t, color, a = s.turn, s.activated_wisdom, c.id
    randoms = random_stream(seed, t, "events")
    group = any(x.is_ancestors for x in c.supports)
    active = ev.PURE_PASSION in s.conditions
    success = c.kind != "train" or random_stream(seed, t, "fail").random() >= c.fail_rate
    kind = "finish" if t == 78 else ("race" if c.objective else "optional") if a == "race" else "background"
    v = event(env, t, kind, color == RED)
    s.tree, s.crystals = list(s.tree), list(s.crystals)
    s.deck_cards = dict(s.deck_cards)
    if a == "race":
        s.race_turns = [*s.race_turns, t]
    elif a == "outing:goddess":
        best = dates.best_date(s, CONFIG) if s.goddess_dates_done is not None else None
        if best:
            key, _, reward = best
            s.goddess_dates_done = s.goddess_dates_done | {key}
            s.goddess_outings_done = len(s.goddess_dates_done)
            for k in STATS:
                v[k] += reward.get(k, 0) + reward.get("all", 0)
            v["sp"] += reward.get("sp", 0)
            v["en"] += reward.get("energy", 0)
            s.max_energy += reward.get("max_energy", 0)
            s.mood = min(5, s.mood + reward.get("mood", 0))
            if key == "you":
                passion_until = t + 4
                s.goddess_outing_open = False
        else:
            v["en"] += 40
    elif c.kind != "train":
        v["en"] += c.energy
        if c.kind == "outing":
            s.mood = min(5, s.mood + 1)
    elif success:
        v.update(c.gains)
        v["en"] += c.energy
        v["sp"] += c.sp
        regular = [x for x in c.supports if not x.is_friend and not x.is_ancestors]
        if color == BLUE and regular:
            # Empirical aggregate from Global event captures. Avoid taking either scorer as truth.
            weights = Counter()
            for card in regular:
                weights[card.card_type if card.card_type in STATS else a] += 1
            for k, n in weights.items():
                v[k] += n * 13.6
            v["sp"] += (23.4 + (0 if baseline else 12)) * len(regular)
        for card in c.supports:
            s.deck_cards[card.card_id] = min(100, card.bond + round(ev.click_bond(card, c.supports, CONFIG, color == BLUE)))
        if group and not active and (s.goddess_outing_open or s.goddess_outings_done):
            if color == BLUE or randoms.random() < .46:
                passion_until = t + randoms.randint(3, 5)
    else:
        v[a] -= 5
        s.mood = max(1, s.mood - 1)
    if success and not color and c.fragment:
        rng = random_stream(seed, t, "tree")
        icon = c.fragment
        count = mech.fragments_awarded(len(s.tree), 2 if c.objective else icon.count)
        for _ in range(count):
            add_shard(s, Fragment(icon.color, icon.type), rng)
        if group and len(s.tree) < 8 and (active or randoms.random() < .5):
            chosen = ev.ancestors_pick(s, len(s.tree), target)[0] or BLUE
            add_shard(s, Fragment(chosen, rng.choice(list(FragType))), rng)
    s.stats = {k: max(0, min(s.cap(k), s.stats[k] + round(v[k]))) for k in STATS}
    s.energy = max(0, min(s.max_energy, s.energy + round(v["en"])))
    s.skill_pts += round(v["sp"])
    return passion_until, success


def following(s, orig, prev, seed, until):
    """Advance the calendar and layout, preserving the simulated career's resources."""
    s = copy(s)
    s.turn = orig.turn
    s.stat_model = None
    s.absorbed_this_turn, s.activated_wisdom, s.blue_bonus = False, None, {}
    s.races_on_offer = orig.races_on_offer
    s.objective_race_next_turn = orig.objective_race_next_turn
    s.fans = orig.fans
    s.stat_caps = orig.stat_caps
    s.aptitudes = orig.aptitudes
    s.mood = max(1, min(5, s.mood + orig.mood - prev.mood))
    if not s.goddess_outing_open and s.goddess_outings_done == 0 and orig.goddess_outing_open:
        s.goddess_outing_open = True
        until = s.turn + 3
    s.conditions = (orig.conditions - {ev.PURE_PASSION}) | ({ev.PURE_PASSION} if until >= s.turn else set())
    # Carry the observed shop/hint context for ranking, with a separate simulated SP ledger.
    for attr in ("learned_skills", "skill_levels", "skill_hints", "skill_tips", "velocity_skills",
                 "speed_skill_hints", "skill_upgrades"):
        setattr(s, attr, getattr(orig, attr))
    s.deck_cards = {k: min(100, v + int(v < 80 and random_stream(seed, s.turn, k).random() < .5))
                    for k, v in s.deck_cards.items()}
    new_board(s, orig, seed)
    return s, until


@lru_cache(maxsize=4096)
def cached_probs(colors, mix):
    return mech.wisdom_color_probs(colors, dict(mix))


def act(s, mode, store):
    advice = ev.advise(copy(s), dict(CONFIG, advisor=mode), store=store)
    return advice.ranked[0], advice.target_color


def rollout(i, r, tape, env, mode, start, seed, baseline=False, *, verify_first=True, track_history=False,
            checkpoints=None):
    entry, states = tape
    store = Saved(str(i), entry) if entry else None
    s = copy(states[start][0])
    year_start = (start - 1) // 24 * 24 + 1
    if track_history and all(t in r["turns"] for t in range(1, start)):
        s.bursts_done = sum(bool(r["turns"][t]["pop"]) for t in range(1, start))
        s.year_start_bursts = sum(bool(r["turns"][t]["pop"]) for t in range(1, year_start))
    elif track_history and year_start in states:
        s.year_start_bursts = states[year_start][0].total_bursts
    x0 = r["turns"][start]
    held = x0["rating"] - stat_score(x0["stats"])
    until = start + 1 if ev.PURE_PASSION in s.conditions else 0
    trace, count = [], Counter()
    due = 0
    for t in range(start, 79):
        x = r["turns"][t]
        orig, post = states[t]
        if t != start:
            s, until = following(s, orig, states[t-1][0], seed, until)
            if track_history and t in (25, 49, 73):
                s.year_start_bursts = s.total_bursts
            # The tape supplies the inherited skill inventory. Transfer its increase
            # out of the SP balance, conserving skill rating + twice unspent SP.
            inventory = x["rating"] - stat_score(x["stats"])
            transfer = min(s.skill_pts, round((inventory - held) / 2))
            s.skill_pts -= transfer
            held += 2 * transfer
        if mode == "logged":
            due += bool(x["pop"])
            use = s.wisdom_ready and due > 0
            due -= int(use)
            target = BLUE if t < 16 else RED
        else:
            top, target = act(s, mode, store)
            use = top.absorb is not None
        if use:
            count["pops"] += 1
            count["red"] += int(s.wisdom_color == RED and t in ANCHORS)
            count["synthetic"] += int(not post or post.activated_wisdom != s.wisdom_color)
            before, entering = s.total_bursts, getattr(s, "year_start_bursts", None)
            s = activate(s, orig, post, seed, t == start)
            if track_history:
                s.bursts_done, s.year_start_bursts = before + 1, entering
            if mode != "logged":
                top, target = act(s, mode, store)
        if mode == "logged":
            c = next((c for c in s.commands if c.id == x["action"] and c.enabled), None)
            if c is None:
                count["fallback"] += 1
                c = next(c for c in orig.commands if c.id == x["action"])
        else:
            c = top.command
        label = (f"absorb {s.activated_wisdom.value} + " if use else "hold + " if s.wisdom_ready else "") + c.id
        if t == start and mode != "logged" and verify_first:
            expected = rb.pick(x, mode)
            if expected.startswith("absorb") != use or ((not use or post) and label != expected):
                raise ValueError(f"{i}/{t}: {label} vs {rb.pick(x, mode)}")
        count["recoveries"] += int(c.kind in ("rest", "outing"))
        count["trains"] += int(c.kind == "train")
        until, ok = advance(s, c, target, env, seed, until, baseline)
        if checkpoints is not None and t in ANCHORS:
            checkpoints[t] = count["pops"], len(s.tree), dict(s.stats)
        count["failures"] += int(not ok)
        trace.append((label, s.energy, len(s.tree), sum(s.stats.values()), s.skill_pts))
    score = stat_score(s.stats) + held + 2 * s.skill_pts
    quality = q.quality(score, rb.vector(s.stats), rb.vector(r["targets"]))
    return dict(career=i, turn=start, group=rb.classify(x0), saved=bool(entry), mode=mode, seed=seed,
                first=trace[0][0], **{k: count[k] for k in ("pops", "red", "synthetic", "recoveries",
                "trains", "failures", "fallback")}, **s.stats, sp=s.skill_pts, **dict(zip(q.MEASURES, quality))), trace

CONFIG = None


def init():
    global CONFIG
    CONFIG = load_config()
    CONFIG["stable_wisdom"] = False
    CONFIG["pacing"]["rae"] = False  # Frozen pair used by the original split benchmark.
    if not default_master().available:
        raise RuntimeError("Need local game database")


def execute(job):
    i, r, env, seed, baseline = job
    tape = load_tape(i)
    t = split(r)
    results, logs = [], []
    with patch.object(ev, "wisdom_color_probs", lambda colors, mix: cached_probs(tuple(colors), tuple(mix.items()))), \
         patch.object(ev, "skill_advice", lambda *args: None), patch.object(ev.planner, "outline", lambda *args: None):
        for mode in ("logged", "stable", "experimental"):
            result, log = rollout(i, r, tape, env, mode, t, seed, baseline)
            results.append(result)
            logs.append(log)
    return results, logs


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seeds", type=int, default=1)
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--first", type=int)
    parser.add_argument("--no-discounts", action="store_true")
    args = parser.parse_args()
    runs, saved = cohort()
    available = json.loads((OUT / "available.json").read_text())
    ids = [i for i in available if (t := split(runs[i])) and all(j in runs[i]["turns"] for j in range(t, 79))]
    ids.sort(key=lambda i: (i not in saved, i))
    ids = ids[:args.first]
    effects = collect(runs)
    print("Paired", len(ids), "saved", len(saved.intersection(ids)), flush=True)
    tag = "pilot" if args.first else "nodiscount" if args.no_discounts else "paired"
    jobs = [(i, runs[i], environment(effects, i), 78 + seed, args.no_discounts)
            for seed in range(args.seeds) for i in ids]
    with ProcessPoolExecutor(args.workers, initializer=init) as pool, \
         (OUT / (tag + ".jsonl")).open("w", encoding="utf-8") as file:
        for j, (results, logs) in enumerate(pool.map(execute, jobs), 1):
            print(json.dumps(dict(results=results, logs=logs)), file=file, flush=True)
            if j % 5 == 0 or j == len(jobs):
                print(j, "/", len(jobs), flush=True)


if __name__ == "__main__":
    main()
