"""Per-run target stats (Milestone 4): which targets, how far along, what a stat point is worth.

Targets
    Five stats plus an SP budget, built on a `config.yaml` preset (`builds`). Which preset
    and which overrides, first match wins:

    1. an explicit override for this run (the panel's editor, saved in the target store),
    2. a default for this character (same store, saved with "default for <name>"),
    3. the aptitude suggestion (`suggest_build`): the best distance aptitude, ties broken
       by the distances of the route's objective races (master.mdb),
    4. `config.build`.

    Every target is clamped to the run's real cap (`chara_info.max_*`).

Projection (documented in docs/targets_report.md)
    projected final = current + expected gain over the turns left. The expected gain blends
    the run's own rate so far with the recorded runs' curve (`data/pace_curve.json`, written
    by tools/build_pace_curve.py):

        own  = (current - start) / (turn - 1) x turns_left x shape(turn)
        ref  = what the recorded runs still gained per stat after this turn
        gain = w x own + (1 - w) x ref,   w = min(1, (turn - 1) / projection_ramp)

    `shape(turn)` is how much faster the recorded runs gained (all stats together) after this
    turn than before it: late turns gain more (higher facility levels, Wisdom bonuses).
    Without the curve file: a built-in rising gain curve and start 120 per stat.

Pace
    Reference value now = start + (target - start) x P(turn), P = the recorded runs' share of
    the total stat gain made by this turn. Ahead / behind beyond `pace_tolerance` x target.

Marginal value (`weight_at`, `stat_value`)
    base weight x smooth taper(current vs target, cap) x 0.5 past 1200 (`half_value_above`:
    in races a point past 1200 counts half) x Fully-Charged Power factor
    x (1 + behind_boost x projected shortfall). M5 values event rewards with `stat_value`.
"""
from __future__ import annotations

import json
import math
import os
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from . import calendar as cal
from .state import APTITUDE_LETTERS, DISTANCES, STATS, STYLES, RunState

ROOT = Path(__file__).resolve().parent.parent
BUILD_FOR_DISTANCE = {"short": "sprint", "mile": "mile", "middle": "medium", "long": "long"}
DEFAULT_SP_TARGET = 2000
FALLBACK_START = 120          # per stat, when the curve file is missing
# Without the curve file: gain per stat on turn t = FALLBACK_RATE[0] + FALLBACK_RATE[1] x t
# (~880 per stat over a run and late turns ~3x early ones, as in the recorded runs).
FALLBACK_RATE = (3.0, 0.21)
FALLBACK_SP_RATE = 35.0       # SP earned per turn, when the curve file is missing
PACE_LABELS = ("behind", "on pace", "ahead")


def _tc(cfg: dict) -> dict:
    return cfg.get("targets") or {}


def distance_category(metres: int) -> str:
    """Race distance -> aptitude key (short <= 1400 < mile <= 1800 < middle <= 2400 < long)."""
    if metres <= 1400:
        return "short"
    if metres <= 1800:
        return "mile"
    if metres <= 2400:
        return "middle"
    return "long"


# ---------------------------------------------------------------- suggestion

@dataclass
class Suggestion:
    build: str
    distance: str
    reason: str


def suggest_build(state: RunState, cfg: dict) -> Suggestion | None:
    """Build from the best distance aptitude; ties broken by the objective races' distances."""
    apt = {d: state.aptitudes[d] for d in DISTANCES if state.aptitudes.get(d)}
    if not apt:
        return None
    best = max(apt.values())
    tied = [d for d in DISTANCES if apt.get(d) == best]
    letter = APTITUDE_LETTERS.get(best, str(best))
    counts = {d: 0 for d in DISTANCES}
    for m in state.objective_distances:
        counts[distance_category(m)] += 1
    if len(tied) > 1 and any(counts[d] for d in tied):
        pick = max(tied, key=lambda d: (counts[d], -tied.index(d)))
        why = (f"{'/'.join(tied)} all {letter}; objectives: "
               + ", ".join(f"{counts[d]} {d}" for d in tied))
    else:
        order = [d for d in _tc(cfg).get("distance_tie_order", ["mile", "middle", "short", "long"]) if d in tied]
        pick = order[0] if order else tied[0]
        why = f"{pick} {letter}" if len(tied) == 1 else f"{'/'.join(tied)} all {letter} (no objective data; tie order)"
    builds = builds_of(cfg)
    build = (_tc(cfg).get("build_for_distance") or BUILD_FOR_DISTANCE).get(pick, BUILD_FOR_DISTANCE[pick])
    if build not in builds:
        return None
    styles = {s: state.aptitudes[s] for s in STYLES if state.aptitudes.get(s)}
    if styles:
        top = max(styles.values())
        why += "; style " + "/".join(s for s in STYLES if styles.get(s) == top) + f" {APTITUDE_LETTERS.get(top, top)}"
    return Suggestion(build, pick, why)


# ---------------------------------------------------------------- store

class TargetStore:
    """Small JSON file: {"runs": {run_id: entry}, "characters": {chara_id: entry}}.

    entry = {"build": <preset>, "stats": {stat: value, ...}, "sp": int, ...}; stats left out
    come from the preset. Read on every call (it is tiny and the panel edits it live).
    """

    def __init__(self, path: str | Path):
        self.path = Path(path)

    def load(self) -> dict:
        try:
            d = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {"runs": {}, "characters": {}}
        d.setdefault("runs", {})
        d.setdefault("characters", {})
        return d

    def _save(self, d: dict) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=self.path.parent, suffix=".tmp")
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(d, f, indent=2, sort_keys=True)
        os.replace(tmp, self.path)

    def run(self, run_key: str) -> dict | None:
        return self.load()["runs"].get(run_key)

    def character(self, chara_id: int) -> dict | None:
        return self.load()["characters"].get(str(chara_id)) if chara_id else None

    def set_run(self, run_key: str, entry: dict | None) -> None:
        d = self.load()
        if entry is None:
            d["runs"].pop(run_key, None)
        else:
            d["runs"][run_key] = entry
        self._save(d)

    def set_character(self, chara_id: int, entry: dict | None) -> None:
        d = self.load()
        if entry is None:
            d["characters"].pop(str(chara_id), None)
        else:
            d["characters"][str(chara_id)] = entry
        self._save(d)


def default_store(cfg: dict) -> TargetStore:
    p = Path(_tc(cfg).get("store", "runs/targets.json"))
    return TargetStore(p if p.is_absolute() else ROOT / p)


def run_key(state: RunState) -> str:
    """Store key of this run: single_mode_chara_id; hand-made states share "manual"."""
    return state.run_id or "manual"


# ---------------------------------------------------------------- targets

@dataclass
class Targets:
    stats: dict[str, int]
    sp: int
    build: str                  # preset the targets start from
    source: str                 # override | character | suggestion | config
    reason: str
    suggestion: Suggestion | None = None
    clamped: list[str] = field(default_factory=list)   # stats whose target was cut to the cap


# Used when config.yaml has no `builds` section (a partial or stale config must not crash advise()).
DEFAULT_BUILDS = {
    "sprint": {"speed": 1300, "stamina": 600, "power": 1100, "guts": 600, "wit": 1000, "sp": 2000},
    "mile": {"speed": 1300, "stamina": 800, "power": 1100, "guts": 600, "wit": 1000, "sp": 2000},
    "medium": {"speed": 1250, "stamina": 950, "power": 1050, "guts": 600, "wit": 950, "sp": 2000},
    "long": {"speed": 1200, "stamina": 1150, "power": 1000, "guts": 650, "wit": 900, "sp": 2000},
}


def builds_of(cfg: dict) -> dict[str, dict]:
    return cfg.get("builds") or DEFAULT_BUILDS


def preset(cfg: dict, build: str | None) -> tuple[str, dict]:
    builds = builds_of(cfg)
    name = build if build in builds else cfg.get("build")
    if name not in builds:
        name = "medium" if "medium" in builds else next(iter(builds))
    return name, builds[name]


def targets_from_entry(state: RunState, cfg: dict, entry: dict, source: str, reason: str,
                       suggestion: Suggestion | None) -> Targets:
    name, base = preset(cfg, entry.get("build"))
    over = entry.get("stats") or {}
    stats, clamped = {}, []
    for s in STATS:
        v = int(over.get(s, base.get(s, 0)) or 0)
        cap = state.cap(s)
        if v > cap:
            v, _ = cap, clamped.append(s)
        stats[s] = max(v, 0)
    sp = int(entry.get("sp", base.get("sp", DEFAULT_SP_TARGET)) or 0)
    return Targets(stats, max(sp, 0), name, source, reason, suggestion, clamped)


def resolve_targets(state: RunState, cfg: dict, store: TargetStore | None = None) -> Targets:
    """Targets for this run: override > character default > aptitude suggestion > config.build."""
    sugg = suggest_build(state, cfg) if _tc(cfg).get("suggest", True) else None
    if store is not None:
        entry = store.run(run_key(state))
        if entry:
            return targets_from_entry(state, cfg, entry, "override", "saved for this run", sugg)
        entry = store.character(state.chara_id)
        if entry:
            who = state.chara_name or f"chara {state.chara_id}"
            return targets_from_entry(state, cfg, entry, "character", f"default for {who}", sugg)
    if sugg:
        return targets_from_entry(state, cfg, {"build": sugg.build}, "suggestion", sugg.reason, sugg)
    name, _ = preset(cfg, cfg.get("build"))
    return targets_from_entry(state, cfg, {"build": name}, "config", f"config build: {name}", None)


# ---------------------------------------------------------------- pace curve

@dataclass
class PaceCurve:
    """Mean per-turn gains of the recorded runs. gains[t][stat] = stat(t) - stat(t-1); "sp" = SP earned."""
    gains: dict[int, dict[str, float]]
    start: dict[str, float]
    last_turn: int = cal.LAST_TURN
    source: str = "fallback"
    runs: int = 0

    def __post_init__(self):
        known = sorted(self.gains)
        self._filled: dict[int, dict[str, float]] = {}
        for t in range(2, self.last_turn + 1):
            if t in self.gains:
                self._filled[t] = self.gains[t]
            elif known:          # a turn no career covers: mean of the 3 nearest turns that are known
                near = sorted(known, key=lambda u: (abs(u - t), u))[:3]
                keys = {k for u in near for k in self.gains[u]}
                self._filled[t] = {k: sum(self.gains[u].get(k, 0.0) for u in near) / len(near) for k in keys}
        self._cum = {}
        acc = 0.0
        for t in range(1, self.last_turn + 1):
            acc += self.total_gain(t) if t > 1 else 0.0
            self._cum[t] = acc

    def gain(self, t: int, key: str) -> float:
        return self._filled.get(t, {}).get(key, 0.0)

    def total_gain(self, t: int) -> float:
        return sum(self.gain(t, s) for s in STATS)

    def cum(self, t: int) -> float:
        return self._cum[min(max(t, 1), self.last_turn)]

    def progress(self, t: int) -> float:
        """P(t): share of the whole run's stat gain made by turn t."""
        end = self.cum(self.last_turn)
        return self.cum(t) / end if end > 0 else (t - 1) / max(self.last_turn - 1, 1)

    def shape(self, t: int) -> float:
        """Gain per turn after t over gain per turn before t (1 = steady)."""
        if t <= 1 or t >= self.last_turn:
            return 1.0
        before = self.cum(t) / (t - 1)
        after = (self.cum(self.last_turn) - self.cum(t)) / (self.last_turn - t)
        return after / before if before > 0 else 1.0

    def remaining(self, t: int, key: str) -> float:
        return sum(self.gain(u, key) for u in range(t + 1, self.last_turn + 1))


def fallback_curve() -> PaceCurve:
    a, b = FALLBACK_RATE
    g = {t: {**{s: a + b * t for s in STATS}, "sp": FALLBACK_SP_RATE} for t in range(2, cal.LAST_TURN + 1)}
    return PaceCurve(g, {s: FALLBACK_START for s in STATS}, source="fallback (no pace curve file)")


_curve_cache: dict[str, tuple[int, PaceCurve]] = {}


def load_curve(cfg: dict) -> PaceCurve:
    """data/pace_curve.json (config `targets.pace_curve`), cached by mtime; fallback when missing."""
    p = Path(_tc(cfg).get("pace_curve", "data/pace_curve.json"))
    p = p if p.is_absolute() else ROOT / p
    try:
        mtime = p.stat().st_mtime_ns
    except OSError:
        return fallback_curve()
    hit = _curve_cache.get(str(p))
    if hit and hit[0] == mtime:
        return hit[1]
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
        curve = curve_from_dict(d, source=p.name)
    except (OSError, ValueError, KeyError, TypeError):
        return fallback_curve()
    _curve_cache[str(p)] = (mtime, curve)
    return curve


def curve_from_dict(d: dict, source: str = "") -> PaceCurve:
    gains = {int(t): {k: float(v) for k, v in g.items()} for t, g in d["gains"].items()}
    start = {s: float(d.get("start", {}).get(s, FALLBACK_START)) for s in STATS}
    return PaceCurve(gains, start, int(d.get("last_turn", cal.LAST_TURN)), source or "curve", int(d.get("runs", 0)))


# ---------------------------------------------------------------- the model

def smoothstep(u: float) -> float:
    u = min(max(u, 0.0), 1.0)
    return u * u * (3 - 2 * u)


def taper(value: float, target: float, cap: float, tp: dict) -> float:
    """Marginal-value multiplier of one more point at `value`: 1 well below target,
    a smooth (smoothstep) fall from start x target to end x target down to `floor`,
    `floor` past that, and a linear fade to 0 over the last `cap_fade` points before the cap.
    Non-increasing in `value` for any target / cap."""
    if value >= cap:
        return 0.0
    a = tp.get("start", 0.85) * target
    b = max(tp.get("end", 1.08) * target, a + 1)
    floor = tp.get("floor", 0.05)
    m = 1.0 - (1.0 - floor) * smoothstep((value - a) / (b - a))
    fade = max(tp.get("cap_fade", 40), 1)
    return m * min(1.0, (cap - value) / fade)


@dataclass
class StatLine:
    stat: str
    value: int
    target: int
    cap: int
    projected: int
    gain_left: int
    ref_now: int
    pace: str            # behind | on pace | ahead
    boost: float         # weight multiplier from the projected shortfall (>= 1)


@dataclass
class StatModel:
    targets: Targets
    lines: dict[str, StatLine]
    sp_value: int
    sp_projected: int
    sp_mult: float
    turn: int
    curve_source: str
    cfg: dict = field(repr=False, default_factory=dict)

    def weight_at(self, stat: str, value: float) -> float:
        """Marginal weight of `stat` at `value` (weighted stat points per point)."""
        ln = self.lines[stat]
        tc = _tc(self.cfg)
        base = (self.cfg.get("weights") or {}).get("stat", {}).get(stat, 1.0)
        m = taper(value, ln.target, ln.cap, tc.get("taper") or {})
        half = tc.get("half_value_above")
        if half is None:
            half = 1200
        if half and value >= half:      # in races a point past 1200 counts half
            m *= tc.get("half_value_mult", 0.5)
        if stat == "power" and tc.get("power_soft_cap"):
            soft = tc["power_soft_cap"]
            m *= 1.0 - (1.0 - tc.get("power_over_mult", 0.2)) * smoothstep((value - soft) / 50.0)
        return base * m * ln.boost

    def weight(self, stat: str) -> float:
        return self.weight_at(stat, self.lines[stat].value)

    def value(self, stat: str, delta: float) -> float:
        """Value of +delta (or -delta) of `stat` from its current value: the integral of weight_at."""
        if not delta:
            return 0.0
        v0 = self.lines[stat].value
        lo, hi = sorted((v0, v0 + delta))
        steps = max(1, min(int(math.ceil((hi - lo) / 5)), 60))
        h = (hi - lo) / steps
        total = sum(self.weight_at(stat, lo + (i + 0.5) * h) for i in range(steps)) * h
        return total if delta > 0 else -total


def project(state: RunState, curve: PaceCurve, cfg: dict) -> dict[str, tuple[int, int]]:
    """stat -> (projected final, expected gain left). See the module docstring."""
    t = max(state.turn, 1)
    left = max(curve.last_turn - t, 0)
    ramp = max(_tc(cfg).get("projection_ramp", 12), 1)
    w = min(1.0, (t - 1) / ramp)
    out = {}
    for s in STATS:
        cur = state.stats.get(s, 0)
        own = max(cur - curve.start.get(s, FALLBACK_START), 0) / (t - 1) * left * curve.shape(t) if t > 1 else 0.0
        gain = w * own + (1 - w) * curve.remaining(t, s)
        proj = min(cur + gain, state.cap(s))
        out[s] = (int(round(proj)), int(round(proj - cur)))
    return out


def build_model(state: RunState, cfg: dict, targets: Targets | None = None,
                store: TargetStore | None = None, curve: PaceCurve | None = None) -> StatModel:
    targets = targets or resolve_targets(state, cfg, store)
    curve = curve or load_curve(cfg)
    tc = _tc(cfg)
    proj = project(state, curve, cfg)
    p = curve.progress(state.turn)
    tol = tc.get("pace_tolerance", 0.05)
    boost_max, full = tc.get("behind_boost", 0.3), max(tc.get("behind_full", 0.15), 1e-6)
    lines = {}
    for s in STATS:
        cur, tgt, cap = state.stats.get(s, 0), targets.stats[s], state.cap(s)
        start = curve.start.get(s, FALLBACK_START)
        ref = start + (tgt - start) * p if tgt > start else tgt
        band = tol * max(tgt, 1)
        pace = "ahead" if cur > ref + band else ("behind" if cur < ref - band else "on pace")
        pr, gl = proj[s]
        short = max(tgt - pr, 0) / max(tgt, 1)
        boost = 1.0 + boost_max * min(short / full, 1.0)
        lines[s] = StatLine(s, cur, tgt, cap, pr, gl, int(round(ref)), pace, round(boost, 3))
    sp_left = curve.remaining(state.turn, "sp")
    sp_proj = int(round(state.skill_pts + sp_left))
    sp_mult = max(taper(sp_proj, max(targets.sp, 1), float("inf"), tc.get("taper") or {}), tc.get("sp_floor", 0.6))
    return StatModel(targets, lines, state.skill_pts, sp_proj, round(sp_mult, 3), state.turn, curve.source, cfg)


def stat_model(state: RunState, cfg: dict) -> StatModel:
    """The model `evaluate.advise` attached to the state, or a fresh one (suggestion/config targets)."""
    m = state.stat_model
    if (isinstance(m, StatModel) and m.cfg is cfg and m.turn == state.turn
            and all(ln.value == state.stats.get(s, 0) for s, ln in m.lines.items())):
        return m
    return build_model(state, cfg)


def stat_value(state: RunState, stat: str, delta: float, cfg: dict) -> float:
    """Weighted value of `delta` points of `stat` for this run (reusable by event advice, M5)."""
    if stat in ("sp", "skill_pts"):
        return delta * (cfg.get("weights") or {}).get("skill_pts", 0.5) * stat_model(state, cfg).sp_mult
    return stat_model(state, cfg).value(stat, delta)
