"""Multi-turn plan: the next turns with the insight tree in the model.

gm/lookahead.py rolls energy forward on one typical training and knows nothing about the tree.
This model plays the next turns on boards sampled from recorded ones (data/planner_boards.json):
trainings, Wit, rest, outings and an optional race, every one with its own fragment icon. It picks
the best option on each board and keeps energy and the tree in its state, so it knows that a rest
is cheap when it carries the Red icon and dear when the tree still needs doubles.

Two uses:

* `apply` (`planner.score`): the `push` term, only while the current tree is a Red anchor tree
  still being filled. It is what the tree changes about the value of the energy an option leaves:

      push = [V_tree(e1) - V_tree(e0)] - [V_plain(e1) - V_plain(e0)]

  e0 = energy now, e1 = after the option. Average the tree term over success and failure,
  keeping the original tree on failed training. V_plain is the
  same boards without a tree. The shard itself keeps its value in `fragments`, so nothing is
  counted twice, and every other turn scores exactly as before.
* `outline` (`planner.enabled`): the plan the panel shows after the suggested action, one step per
  turn, with the share of boards on which each kind of action is best and the odds of the Red pop.

Evidence and limits: docs/planner_report.md.
"""
from __future__ import annotations

import json
import random
from collections import ChainMap
from dataclasses import dataclass, field, replace
from functools import lru_cache
from math import comb

from . import calendar as cal
from . import lookahead, wisdom_trial
from .mechanics import TREE_SIZE, Color, fragments_awarded, wisdom_color_from_full
from .paths import ROOT

DEFAULTS = {
    "enabled": False,       # the plan card
    "score": False,         # the `push` term in the ranking: true, false or "experimental" (that advisor only)
    "weight": 1.0,          # multiplier on the `push` term
    "horizon": 4,           # turns shown when no Red anchor is near
    "boards": 16,           # sampled boards per future turn
}
BOARDS_PATH = ROOT / "data" / "planner_boards.json"
# Used without the table: one board with a plain icon everywhere.
FALLBACK = [[["train", 1.15, "r", 1, 0], ["train", 0.85, "b", 1, 0], ["train", 0.7, "y", 1, 0],
             ["wit", 0.75, "b", 1, 0], ["rest", 0.0, "y", 1, 0]]]
# Progenitors on the facility: 168 of 281 trainings gave an extra shard. The player picks its colour.
P_EXTRA = 0.6
# Energy on a grid of 5, which keeps the states few: captures say -19 / +6, and -21 in summer camp.
ENERGY = {"train": -20, "wit": 5, "rest": 50, "outing": 10, "goddess": 40, "race": -15}
SUMMER_REST = 40
TRAININGS = ("train", "wit")
RECOVERY = ("rest", "outing", "goddess")

# A tree: shards, slot 1 is the target colour, slot 5 is, target shards (0 once the colour is settled).
EMPTY = (0, False, False, 0)
FULL = (TREE_SIZE, True, True, 0)


def settings(cfg: dict) -> ChainMap:
    return ChainMap(cfg.get("planner") or {}, DEFAULTS)


def scoring(cfg: dict) -> bool:
    """Does the ranking use the `push` term for the chosen advisor?"""
    on = settings(cfg)["score"]
    if on == "wisdom":
        return wisdom_trial.enabled(cfg)
    return cfg.get("advisor") == "experimental" if on == "experimental" else bool(on)


@lru_cache(maxsize=None)
def add_shards(tree: tuple, hits: tuple) -> tuple:
    """The tree after shards landing in order; each of `hits` = is it the target colour?"""
    n, first, fifth, c = tree
    for hit in hits:
        if n >= TREE_SIZE:
            break
        if n == 0:
            first = hit
        elif n == 4:
            fifth = hit
        n, c = n + 1, c + hit
    if n > 4 and first == fifth:
        c = 0                     # both anchors agree: the count no longer matters
    return n, first, fifth, c


def tree_key(colors, target: Color | None) -> tuple:
    return add_shards(EMPTY, tuple(c == target for c in colors))


@lru_cache(maxsize=None)
def target_odds(tree: tuple) -> float:
    """Chance a full tree becomes the target's Wisdom. With one target anchor the other anchor's
    colour competes; the rest of the off-colour shards are split evenly between the two others."""
    _, first, fifth, c = tree
    if first == fifth:
        return 1.0 if first else 0.0
    free = TREE_SIZE - c - 1
    win = sum(comb(free, k) * (1.0 if c > k + 1 else 0.5 if c == k + 1 else 0.0) for k in range(free + 1))
    return win / 2 ** free


@lru_cache(maxsize=1)
def board_table() -> tuple:
    try:
        raw = json.loads(BOARDS_PATH.read_text(encoding="utf-8"))["boards"]
    except (OSError, ValueError, KeyError):
        raw = None
    return tuple(tuple(tuple(o) for o in b) for b in raw or FALLBACK)


@lru_cache(maxsize=1024)
def boards(turn: int, n: int, progenitors: bool, goddess: bool, colours: bool) -> tuple:
    """The sampled boards of a turn: per board ((kind, hits, extra shard), best value) pairs. Seeded,
    so the same state always gets the same advice."""
    rng = random.Random(turn * 1009)
    out = []
    for raw in rng.sample(board_table(), min(n, len(board_table()))):
        want = rng.choice("rby")              # the colours are symmetric: any can play the target
        lucky, best = rng.random() < P_EXTRA, {}
        for kind, value, colour, count, anc in raw:
            if kind == "race" and (not cal.race_available(turn) or cal.is_summer(turn)):
                continue
            if kind == "goddess" and not goddess or kind in ("goddess", "outing") and cal.is_summer(turn):
                continue
            hits = (colours and colour == want,) * count
            key = kind, hits, bool(anc and lucky and progenitors)
            best[key] = max(value, best.get(key, 0.0))
        out.append(tuple(best.items()))
    return tuple(out)


@dataclass
class Plan:
    """Forward model from the decision on `turn` to the start of turn `end`."""
    turn: int
    end: int
    model: lookahead.Model             # fail rates, training value, forced turns
    red_push: bool = False             # the tree is filled for a Red pop on `end`
    v_target: float = 0.0              # the tree's Wisdom (in a push: a Red one, popped on `end`)
    v_other: float = 0.0               # in a push, a Wisdom of another colour
    v_shard: float = 0.0               # one shard of an unfinished tree
    with_tree: bool = True
    n_boards: int = 16
    progenitors: bool = False
    goddess: bool = False
    red_energy: int = 50
    _memo: dict = field(default_factory=dict, repr=False)

    def _boards(self, t: int) -> tuple:
        return boards(t, self.n_boards, self.progenitors, self.goddess, self.red_push)

    def _start(self, e: int, tree: tuple):
        """A full tree is absorbed at the start of a turn, except a Red one kept for the anchor (an
        off-colour one goes at once: a new tree may still make it).
        Returns energy, tree, value, and whether shards can drop this turn."""
        if not self.with_tree or tree[0] < TREE_SIZE:
            return e, tree, 0.0, self.with_tree
        if self.red_push:
            return (e, tree, 0.0, False) if target_odds(tree) >= 0.5 else (e, EMPTY, self.v_other, False)
        return e, EMPTY, self.v_target, False

    def _end(self, e: int, tree: tuple) -> float:
        price = 0.0 if self.end > lookahead.LAST_TRAINING_TURN else self.model.terminal_price
        if not self.with_tree:
            return price * e
        if tree[0] < TREE_SIZE:
            return price * e + tree[0] * self.v_shard
        if not self.red_push:
            return price * e + self.v_target
        odds = target_odds(tree)
        return (odds * (self.v_target + price * self.model.clamp(e + self.red_energy))
                + (1 - odds) * (self.v_other + price * e))

    def _after(self, key: tuple, t: int, e: int, tree: tuple, drops: bool) -> tuple:
        """(fail rate, energy after, tree on success) of an option."""
        kind, hits, extra = key
        cost = SUMMER_REST if kind == "rest" and cal.is_summer(t) else ENERGY[kind]
        if drops:
            tree = add_shards(tree, hits[:fragments_awarded(tree[0], len(hits))])
            if extra:
                tree = add_shards(tree, (self.red_push,))
        return (self.model.fail(e, kind == "wit") if kind in TRAININGS else 0.0), self.model.clamp(e + cost), tree

    def _choices(self, t: int, e: int, tree: tuple, drops: bool) -> list:
        """The best option on each board of the turn: [(value, option key)]."""
        m, known, picks = self.model, {}, []
        summer = m.summer_mult if cal.is_summer(t) else 1.0
        for board in self._boards(t):
            best = None
            for key, share in board:
                if key not in known:
                    fail, e2, after = self._after(key, t, e, tree, drops)
                    v = (1 - fail) * self.value(t + 1, e2, after)
                    if fail:                  # a failed training drops no shard
                        v += fail * (self.value(t + 1, e2, tree) - m.fail_cost)
                    known[key] = v, (1 - fail) * m.v_train * (summer if key[0] in TRAININGS else 1.0)
                base, unit = known[key]
                v = base + unit * share
                if best is None or v > best[0]:
                    best = v, key
            picks.append(best)
        return picks

    def value(self, t: int, e: int, tree: tuple = EMPTY) -> float:
        """Expected value of playing turns t .. end-1 well, entering t with energy e."""
        if t >= self.end:
            return self._end(e, tree)
        state = t, e, tree
        if state in self._memo:
            return self._memo[state]
        e, tree, v, drops = self._start(e, tree)
        if t in self.model.forced:
            v += sum(p * self.value(t + 1, e, tr) for p, tr in self._race(tree, drops))
        else:
            picks = self._choices(t, e, tree, drops)
            v += sum(p[0] for p in picks) / len(picks)
        self._memo[state] = v
        return v

    def _race(self, tree: tuple, drops: bool) -> list:
        """An objective race: no choice, two shards of the board's colour."""
        if not drops:
            return [(1.0, tree)]
        n = fragments_awarded(tree[0], 2)
        if not self.red_push:
            return [(1.0, add_shards(tree, (False,) * n))]
        return [(1 / 3, add_shards(tree, (True,) * n)), (2 / 3, add_shards(tree, (False,) * n))]

    def walk(self, e: int, tree: tuple | dict[tuple, float]) -> tuple[list[dict], dict]:
        """Follow the best play forward. Per turn: the share of boards each kind of action wins, mean
        energy and shards at its start. Then the state distribution at the start of `end`."""
        trees = tree if isinstance(tree, dict) else {tree: 1.0}
        dist = {(e, tr): p for tr, p in trees.items()}
        steps = []
        for t in range(self.turn + 1, self.end):
            nxt, share, pop = {}, {}, 0.0
            icon = {True: [0.0, 0.0], False: [0.0, 0.0]}      # a wanted recovery icon? -> [seen, taken]
            for (e0, tr0), p in dist.items():
                e1, tr, _, drops = self._start(e0, tr0)
                pop += p * (tr0[0] >= TREE_SIZE > tr[0])
                if t in self.model.forced:
                    share["race"] = share.get("race", 0.0) + p
                    for q, tr2 in self._race(tr, drops):
                        nxt[(e1, tr2)] = nxt.get((e1, tr2), 0.0) + p * q
                    continue
                picks = self._choices(t, e1, tr, drops)
                w = p / len(picks)
                for board, (_, key) in zip(self._boards(t), picks):
                    rests = key[0] in RECOVERY
                    kind = "rest" if rests else key[0]
                    share[kind] = share.get(kind, 0.0) + w
                    wanted = drops and any(k[0] in RECOVERY and (len(k[1]) == 2 or any(k[1])) for k, _ in board)
                    icon[wanted][0] += w
                    icon[wanted][1] += w * rests
                    fail, e2, after = self._after(key, t, e1, tr, drops)
                    for q, tr2 in ((1 - fail, after), (fail, tr)):
                        if q:
                            nxt[(e2, tr2)] = nxt.get((e2, tr2), 0.0) + w * q
            steps.append({"turn": t, "share": share, "pop": pop,
                          "energy": sum(p * s[0] for s, p in dist.items()),
                          "shards": sum(p * s[1][0] for s, p in dist.items()),
                          "rest_if_icon": icon[True][1] / icon[True][0] if icon[True][0] else None,
                          "rest_else": icon[False][1] / icon[False][0] if icon[False][0] else None})
            dist = nxt
        return steps, dist


# ---------------------------------------------------------------- wiring

def build(state, cfg: dict, recs, pace, cvals: dict | None = None) -> Plan:
    """The plan's model for this state. `cvals` = evaluate.colour_values of the tree being filled."""
    from .evaluate import _sec
    s, fc = settings(cfg), _sec(cfg, "fragments")
    red_push = pace.red_tree and not state.wisdom_ready and pace.deadline is not None
    end = pace.deadline if red_push else min(state.turn + 1 + int(s["horizon"]), cal.GM_TURN)
    v_target = v_other = fc["wisdom_value"]
    if cvals:
        active = fc.get("wisdom_active_value", 30)
        v_target = v_other = sum(cvals.values()) / len(cvals) + active
        if red_push:
            v_target = cvals[Color.RED] + active
            v_other = (cvals[Color.BLUE] + cvals[Color.YELLOW]) / 2 + active
    goddess = any(c.id == "outing:goddess" for c in state.commands)
    return Plan(turn=state.turn, end=max(end, state.turn + 1), model=lookahead.build(state, cfg, recs),
                red_push=red_push, v_target=v_target, v_other=v_other, v_shard=v_other / TREE_SIZE,
                n_boards=int(s["boards"]), goddess=goddess and state.goddess_outings_done not in (4, 5),
                progenitors=goddess or any(x.is_ancestors for c in state.commands for x in c.supports),
                red_energy=int(_sec(cfg, "absorb").get("red_energy", 50)))


def tree_after(rec, state, red_push: bool) -> tuple:
    """The tree the option leads to when it succeeds."""
    if rec.absorb is not None or state.absorbed_this_turn:
        return EMPTY                      # nothing drops on the turn of an absorb
    target = Color.RED if red_push else None
    tree, cmd = tree_key(state.tree_colors, target), rec.command
    if cmd.fragment:
        n = fragments_awarded(tree[0], 2 if cmd.objective else cmd.fragment.count)
        tree = add_shards(tree, (cmd.fragment.color == target,) * n)
    return tree


def tree_outcomes(rec, state, red_push: bool) -> dict:
    """Tree probabilities after today's action, before planning tomorrow."""
    after = tree_after(rec, state, red_push)
    cmd = rec.command
    if cmd.kind == "train" and cmd.fail_rate and not (rec.absorb or state.absorbed_this_turn):
        before = tree_key(state.tree_colors, Color.RED if red_push else None)
        if before != after:
            if cmd.fail_rate >= 1:
                return {before: 1.0}
            return {after: 1 - cmd.fail_rate, before: cmd.fail_rate}
    return {after: 1.0}


def grid(e: int) -> int:
    return 5 * round(e / 5)


def apply(state, cfg: dict, recs, plan: Plan) -> None:
    """Add the `push` term to each option (in place) while a Red anchor tree is being filled."""
    if not plan.red_push or plan.end - state.turn < 2:
        return
    weight = float(settings(cfg)["weight"])
    plain = replace(plan, with_tree=False, _memo={})
    t, e0 = state.turn + 1, grid(state.energy)
    for r in recs:
        e1 = grid(lookahead.energy_after(r, state, cfg))
        if e1 == e0:
            continue
        v = sum(p * (plan.value(t, e1, tree) - plan.value(t, e0, tree))
                for tree, p in tree_outcomes(r, state, True).items())
        v += plain.value(t, e0) - plain.value(t, e1)
        v = round(weight * v, 1)
        if v:
            r.breakdown["push"] = v
            r.score = round(r.score + v, 1)
            if abs(v) >= 5:
                r.reasons.append(f"Red push to turn {plan.end}: ending this turn on {e1} energy ({v:+.0f})")


WORDS = {"train": "train", "wit": "Wit", "rest": "rest or outing", "race": "race"}


def _step(s: dict, plan: Plan) -> dict:
    ranked = sorted(s["share"].items(), key=lambda kv: -kv[1])
    top, second = ranked[0], ranked[1] if len(ranked) > 1 else ("", 0.0)
    notes = []
    if cal.is_summer(s["turn"]):
        notes.append("summer camp")
    if s["turn"] in plan.model.forced:
        notes.append("objective race, 2 shards")
    else:
        if s["pop"] >= 0.5:
            notes.append("absorb the Wisdom first")
        yes, no = s["rest_if_icon"], s["rest_else"]
        if top[0] != "rest" and s["share"].get("rest", 0.0) >= 0.15 and None not in (yes, no) and yes - no >= 0.2:
            notes.append(f"rest or outing if it shows {'Red or ' if plan.red_push else ''}×2")
        elif second[1] >= 0.25:
            notes.append(f"or {WORDS[second[0]]}, depending on the board")
    return {"turn": s["turn"], "label": cal.label(s["turn"]), "do": WORDS[top[0]], "note": "; ".join(notes),
            "share": {k: round(v, 2) for k, v in ranked}, "energy": round(s["energy"]),
            "shards": round(s["shards"], 1)}


def outline(state, cfg: dict, best, plan: Plan) -> dict | None:
    """The plan after the option `best`, for the panel."""
    if state.turn >= cal.GM_TURN - 1:
        return None
    odds = wisdom_color_from_full(state.tree_colors) if len(state.tree) == TREE_SIZE else {}
    red = state.wisdom_color == Color.RED if state.wisdom_color else odds.get(Color.RED, 0) >= 0.5
    held = best.hold and red and best.breakdown.get("wait", 0) > 0
    if held:                              # a full Red tree waits for its anchor: only energy is left to play
        plan = replace(plan, end=state.turn + best.wait, with_tree=False, _memo={})
    trees = {FULL: 1.0} if best.hold else tree_outcomes(best, state, plan.red_push)
    steps, end = plan.walk(grid(lookahead.energy_after(best, state, cfg)), trees)
    out = {"steps": [_step(s, plan) for s in steps], "goal": "", "ready": None}
    if plan.red_push or held:
        ready = 1.0 if held else sum(p * target_odds(tr) for (_, tr), p in end.items() if tr[0] >= TREE_SIZE)
        out |= {"anchor": plan.end, "goal": f"Pop Red on turn {plan.end} ({cal.label(plan.end)})",
                "ready": round(ready, 2), "held": held}
    return out if out["steps"] or out["goal"] else None
