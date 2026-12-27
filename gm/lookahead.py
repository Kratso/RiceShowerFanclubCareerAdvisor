"""Milestone 8: a few turns of lookahead over energy and the calendar, for the main-turn scorer.

The one-turn scorer prices energy linearly (`weights.energy`, x1.6 below 50, x1.3 before
summer camp). That price was tuned on the recorded runs and fits ordinary stretches, but it
can't see the calendar: that a forced race turn or a Red push is coming and a rest won't fit
in it, that summer camp's trainings are worth more energy, that energy left on turn 77 is
wasted, or that a Red held for its anchor brings its +50 energy on that turn.

With `lookahead.enabled`, every option gets a `lookahead` term from a small exhaustive
rollout (3 actions per turn, `depth` turns, `discount` per turn) of a forward model of the
next turns, built once per state. In the default mode, `correction`, the linear energy terms
stay and the term is what the calendar changes:

    lookahead = [V_cal(e1) - V_cal(e0)] - [V_flat(e1) - V_flat(e0)]

e0 = energy now, e1 = energy after the option (a Red absorb's +50 included). V_flat is the
same rollout on a calendar with nothing on it, so on an ordinary stretch the term is 0 and the
tuned one-turn ranking is unchanged. In mode `full` the linear energy terms are dropped and
the term is V_cal(e1) - V_cal(e0) alone (it cost 21 top-1 picks: docs/lookahead_report.md).

The forward model:

* three actions per turn: a main training (`train_energy`, -19 / -21 in summer camp), Wit
  (+6) and a rest (+50; the summer outing +40). A main training is worth what this turn's two
  best non-Wit trainings are worth over a rest (stats, SP, hints, bond, facility: a good board
  at this point of the run, taper included; fragments are left out since rests and outings
  carry icons too). Wit and rest get `wit_share` / `rest_share` of it;
* the fail rate a training would show at that energy, fitted on the captures (1,140 boards):
  main trainings 0.022 x (50 - energy), Wit 0.022 x (33 - energy), clamped to 0..1. A failure
  loses the gain and costs `weights.fail_mood_penalty` plus a mood step;
* the calendar (V_cal only): objective-race turns and the GM race are forced (no choice, no
  energy change); summer camp trainings are worth `summer_mult` x more; nothing after the last
  training turn (77) has any use for energy; in a Red push (the 5 turns before a Red anchor:
  43-47, 67-71, 73-77) a rest costs `push_flex` more, and Wit `wit_push_share` of that, since
  the tree must take the best Red / x2 icon wherever it is; a Red held for its anchor brings
  its +50 on the anchor turn;
* past the horizon, energy is worth `terminal_price` per point.

Mood, the tree and the boards themselves are not simulated: mood steps keep their one-turn
value (`mood_change_value`), fragments their pacing value.
"""
from __future__ import annotations

from collections import ChainMap
from dataclasses import dataclass, field

from . import calendar as cal
from .mechanics import Color

DEFAULTS = {
    "enabled": False, "mode": "correction", "depth": 3, "discount": 0.9,
    "train_energy": -19, "summer_train_energy": -21, "wit_energy": 6,
    "rest_energy": 50, "summer_rest_energy": 40,
    "wit_share": 0.8, "rest_share": 0.0, "summer_mult": 1.15,
    "push_flex": 0, "wit_push_share": 0.5, "push_turns": 5,
    "fail_slope": 0.022, "fail_zero": 50, "wit_fail_zero": 33,
    "terminal_price": 0.35, "jitter": 0,
}
MODEL_KEYS = ("depth", "discount", "train_energy", "summer_train_energy", "wit_energy", "rest_energy",
              "summer_rest_energy", "wit_share", "rest_share", "summer_mult", "push_flex",
              "wit_push_share", "fail_slope", "fail_zero", "wit_fail_zero", "terminal_price")
# Breakdown keys that make a training worth more than a rest on a future turn. Fragments are
# left out: rests and outings carry fragment icons too (1,952 of 2,515 boards in the captures).
TRAINING_KEYS = ("stats", "skill_pts", "hints", "bond", "facility", "pure_passion")
LAST_TRAINING_TURN = cal.GM_TURN - 1


def settings(cfg: dict) -> ChainMap:
    return ChainMap(cfg.get("lookahead") or {}, DEFAULTS)


def enabled(cfg: dict) -> bool:
    return bool(settings(cfg)["enabled"])


def full_mode(cfg: dict) -> bool:
    return enabled(cfg) and settings(cfg)["mode"] == "full"


def push_turns(cfg: dict, n: int | None = None) -> frozenset[int]:
    """The `push_turns` turns before each Red anchor (the Junior one only with pacing.junior_red)."""
    from .evaluate import _c
    n = settings(cfg)["push_turns"] if n is None else n
    anchors = ((cal.JUNIOR_RED_ANCHOR,) if _c(cfg, "pacing", "junior_red") else ()) + cal.RED_ANCHORS
    out = set()
    for a in anchors:
        start = cal.SWBC_TURN + 1 if a == cal.GM_TURN else a - n     # the GM push starts after the SWBC
        out |= set(range(start, a))
    return frozenset(out)


@dataclass
class Model:
    """Forward model of the next turns, seen from the decision on `turn`."""
    turn: int
    max_energy: int
    v_train: float               # a good main training on a future turn, over a rest
    fail_cost: float             # a failed training's cost beyond the lost gain
    forced: frozenset = frozenset()   # turns with no choice (objective races, the GM race)
    push: frozenset = frozenset()     # Red push turns
    flat: bool = False           # a calendar with nothing on it (no forced turns, summer, push or end)
    depth: int = 3
    discount: float = 0.9
    train_energy: int = -19
    summer_train_energy: int = -21
    wit_energy: int = 6
    rest_energy: int = 50
    summer_rest_energy: int = 40
    wit_share: float = 0.8
    rest_share: float = 0.0
    summer_mult: float = 1.15
    push_flex: float = 0.0
    wit_push_share: float = 0.5
    fail_slope: float = 0.022
    fail_zero: float = 50
    wit_fail_zero: float = 33
    terminal_price: float = 0.35
    _memo: dict = field(default_factory=dict, repr=False)

    def fail(self, energy: int, wit: bool = False) -> float:
        zero = self.wit_fail_zero if wit else self.fail_zero
        return min(max(self.fail_slope * (zero - energy), 0.0), 1.0)

    def clamp(self, e: float) -> int:
        return int(min(max(e, 0), self.max_energy))

    def flat_copy(self) -> "Model":
        kw = {k: getattr(self, k) for k in MODEL_KEYS}
        return Model(turn=self.turn, max_energy=self.max_energy, v_train=self.v_train,
                     fail_cost=self.fail_cost, flat=True, **kw)

    def value(self, energy: int, later: dict[int, int] | None = None, jitter: int = 0) -> float:
        """Best discounted value of the next `depth` turns starting with `energy` on turn+1.
        `later` = energy arriving at the start of a turn (a held Red's +50 on its anchor).
        `jitter` > 0 averages over energy -j / 0 / +j (events move energy by a few points a
        turn), which keeps a step in the fail curve from deciding a near-tie by itself."""
        ev = () if self.flat else tuple(sorted((later or {}).items()))
        if jitter <= 0:
            return self._v(self.turn + 1, 0, self.clamp(energy), ev)
        return sum(self._v(self.turn + 1, 0, self.clamp(energy + d), ev) for d in (-jitter, 0, jitter)) / 3

    def plan(self, energy: int, later: dict[int, int] | None = None) -> list[str]:
        """The rollout's best line, one word per turn."""
        ev = () if self.flat else tuple(sorted((later or {}).items()))
        out, t, e = [], self.turn + 1, self.clamp(energy)
        for k in range(self.depth):
            if self._over(t):
                break
            e = self.clamp(e + dict(ev).get(t, 0))
            if not self.flat and t in self.forced:
                out.append("race")
                t += 1
                continue
            best = max(self._options(t, e), key=lambda o: o[1] + self.discount * self._v(t + 1, k + 1, o[2], ev))
            out.append(best[0])
            e, t = best[2], t + 1
        return out

    def _over(self, t: int) -> bool:
        return not self.flat and t > LAST_TRAINING_TURN

    def _options(self, t: int, e: int) -> list[tuple[str, float, int]]:
        summer = not self.flat and cal.is_summer(t)
        push = not self.flat and t in self.push
        mult = self.summer_mult if summer else 1.0
        cost = self.summer_train_energy if summer else self.train_energy
        f, fw = self.fail(e), self.fail(e, wit=True)
        train = (1 - f) * self.v_train * mult - f * self.fail_cost
        wit = (1 - fw) * self.v_train * self.wit_share * mult - fw * self.fail_cost
        rest = self.v_train * self.rest_share
        if push:
            rest -= self.push_flex
            wit -= self.push_flex * self.wit_push_share
        return [("train", train, self.clamp(e + cost)),
                ("wit", wit, self.clamp(e + self.wit_energy)),
                ("rest", rest, self.clamp(e + (self.summer_rest_energy if summer else self.rest_energy)))]

    def _v(self, t: int, k: int, e: int, ev: tuple) -> float:
        if self._over(t):
            return 0.0                       # energy has no use after the last training turn
        if k >= self.depth:
            return self.terminal_price * e
        key = (t, k, e, ev)
        hit = self._memo.get(key)
        if hit is not None:
            return hit
        e = self.clamp(e + dict(ev).get(t, 0))
        if not self.flat and t in self.forced:
            v = self.discount * self._v(t + 1, k + 1, e, ev)
        else:
            v = max(r + self.discount * self._v(t + 1, k + 1, e2, ev) for _, r, e2 in self._options(t, e))
        self._memo[key] = v
        return v


def gross(rec) -> float:
    """What a training is worth over a rest: its stats, SP, hints, bond, facility progress."""
    return sum(rec.breakdown.get(k, 0.0) for k in TRAINING_KEYS)


def build(state, cfg: dict, recs) -> Model:
    from .evaluate import _sec, mood_change_value
    s = settings(cfg)
    plain = [r for r in recs if r.absorb is None and r.command.kind == "train"]
    trains = sorted((gross(r) for r in plain if r.command.id != "wit"), reverse=True)[:2] or \
        sorted((gross(r) for r in plain), reverse=True)[:2]
    v_train = sum(trains) / len(trains) if trains else (cfg.get("wisdom") or {}).get("typical_training", 50)
    fail_cost = _sec(cfg, "weights")["fail_mood_penalty"] - mood_change_value(-1, state, cfg)
    forced = frozenset(t for t in state.objective_turns if t > state.turn) | {cal.GM_TURN}
    return Model(turn=state.turn, max_energy=state.max_energy, v_train=max(v_train, 0.0),
                 fail_cost=fail_cost, forced=forced, push=push_turns(cfg),
                 **{k: s[k] for k in MODEL_KEYS})


def later_energy(rec, state, cfg: dict) -> dict[int, int]:
    """Energy a Red held for its anchor brings on the anchor turn."""
    from .evaluate import _sec
    if not rec.hold or rec.wait <= 0 or state.wisdom_color != Color.RED or rec.breakdown.get("wait", 0) <= 0:
        return {}           # only a hold for a Red anchor says when the Red will be absorbed
    return {state.turn + rec.wait: int(_sec(cfg, "absorb").get("red_energy", 50))}


def energy_after(rec, state, cfg: dict) -> int:
    from .evaluate import _sec
    e = state.energy
    if rec.absorb == Color.RED:
        e = min(e + _sec(cfg, "absorb").get("red_energy", 50), state.max_energy)
    return min(max(e + rec.energy, 0), state.max_energy)


def apply(state, cfg: dict, recs) -> Model:
    """Add each option's lookahead term (in place). Mode `full` also drops the linear energy terms."""
    model = build(state, cfg, recs)
    full = settings(cfg)["mode"] == "full"
    flat = None if full else model.flat_copy()
    j = int(settings(cfg)["jitter"])
    ref = model.value(state.energy, jitter=j) - (0.0 if full else flat.value(state.energy, jitter=j))
    for r in recs:
        if full:
            r.score -= r.breakdown.pop("energy", 0.0) + r.breakdown.pop("red_energy", 0.0)
        e1 = energy_after(r, state, cfg)
        later = later_energy(r, state, cfg)
        la = model.value(e1, later, j) - (0.0 if full else flat.value(e1, jitter=j)) - ref
        r.breakdown["lookahead"] = round(la, 1)
        if abs(la) >= 5:
            line = " → ".join(model.plan(e1, later))
            future = f"then {line}" if line else "no training turns left"
            r.reasons.append(f"lookahead: {e1} energy after, {future} ({la:+.0f})")
        r.score = round(r.score + la, 1)
    return model
