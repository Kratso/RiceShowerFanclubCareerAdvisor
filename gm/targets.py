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

from gm.paths import ROOT  # noqa: E402  (GM_HOME in the desktop app)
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


# ---------------------------------------------------------------- run goal

GOAL_KINDS = ("cm", "loh", "tt")


@dataclass
class Goal:
    """What the run is trained for: Champions Meeting, League of Heroes or Team Trials, at one
    distance and running style (`goal:` in config.yaml; "auto" = from the aptitudes)."""
    kind: str
    distance: str
    style: str
    ground: str | None         # None = hints aren't judged by ground
    reason: str
    picked: bool = False       # set for this run on the panel's run-setup picker
    event: str | None = None   # PvP event key (data/pvp_events.json), e.g. "cm-23"
    variant: str = ""          # the event's stat-line variant ("" = base line)
    track: int | None = None   # racecourse id of the event (None = hints aren't judged by track)

    def hint_relevance(self, tags, irrelevant: float) -> float:
        """1 for a skill that works at this style / distance / ground / track (or any), else `irrelevant`."""
        ok = ((not tags.styles or self.style in tags.styles)
              and (not tags.distances or self.distance in tags.distances)
              and (not tags.grounds or self.ground is None or self.ground in tags.grounds)
              and (not getattr(tags, "tracks", None) or self.track is None or self.track in tags.tracks))
        return 1.0 if ok else irrelevant


_EVENTS_CACHE: dict[str, tuple[float, dict]] = {}
# Racecourse ids (skill_data `track_id==N`) by the names data/pvp_events.json uses.
TRACK_IDS = {"sapporo": 10001, "hakodate": 10002, "niigata": 10003, "fukushima": 10004, "nakayama": 10005,
             "tokyo": 10006, "chukyo": 10007, "kyoto": 10008, "hanshin": 10009, "kokura": 10010, "oi": 10101}


def pvp_events(cfg: dict) -> dict[str, dict]:
    """PvP events with stat recommendations (`targets.pvp_events`, default data/pvp_events.json),
    by key. Re-read when the file changes."""
    path = Path(_tc(cfg).get("pvp_events") or ROOT / "data" / "pvp_events.json")
    if not path.is_absolute():
        path = ROOT / path
    try:
        mtime = path.stat().st_mtime
    except OSError:
        return {}
    hit = _EVENTS_CACHE.get(str(path))
    if hit and hit[0] == mtime:
        return hit[1]
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    events = {e["key"]: e for e in data.get("events", ()) if e.get("key")}
    _EVENTS_CACHE[str(path)] = (mtime, events)
    return events


def _lead_int(v) -> int | None:
    """Leading number of a guide cell: "1200+" -> 1200, "650*" -> 650, "1200+1-2 Gold" -> 1200."""
    digits = ""
    for ch in str(v or "").strip():
        if ch.isdigit():
            digits += ch
        else:
            break
    return int(digits) if digits else None


def event_line(event: dict, style: str, variant: str = "") -> dict[str, int]:
    """The event's stat line for this style and variant: the base ("everyone", no label) line,
    then this style's unlabelled row, then the chosen variant's row (its own style or everyone);
    later non-empty cells win."""
    rows = event.get("stats") or ()
    order = ([r for r in rows if r.get("style") == "everyone" and not r.get("label")]
             + [r for r in rows if r.get("style") == style and not r.get("label")]
             + [r for r in rows if variant and r.get("label") == variant and r.get("style") in ("everyone", style)])
    line: dict[str, int] = {}
    for r in order:
        for k in STATS:
            v = _lead_int(r.get(k))
            if v is not None:
                line[k] = v
    return line


def event_variants(event: dict, style: str | None = None) -> list[str]:
    return [r["label"] for r in event.get("stats") or ()
            if r.get("label") and (style is None or r.get("style") in ("everyone", style))]


def best_style(state: RunState, order=STYLES) -> str:
    apt = {s: state.aptitudes.get(s, 0) for s in STYLES}
    top = max(apt.values()) if apt else 0
    return next((s for s in order if apt.get(s) == top), "senko") if top else "senko"


def run_goal(state: RunState, cfg: dict, picked: dict | None = None) -> Goal:
    """The run's goal: what was picked for this run on the panel (`picked`, saved with the
    run's targets), else config `goal:`, with "auto" filled from the aptitudes."""
    from .characters import default_goal
    # The trainee's default (data/characters.json) stands in until a goal is picked on the panel.
    g = {**(cfg.get("goal") or {}), **((default_goal(state, cfg) or {}) if not picked else {}), **(picked or {})}
    event = pvp_events(cfg).get(g.get("event") or "")
    kind = str(g.get("type", "cm")).lower()
    if event:
        kind = event["key"].split("-")[0]           # the event fixes type and distance
        g["distance"] = event.get("distance", g.get("distance"))
    kind = kind if kind in GOAL_KINDS else "cm"
    why = [event["name"]] if event else []
    dist = str(g.get("distance", "auto")).lower()
    if dist not in DISTANCES:
        sugg = suggest_build(state, cfg)
        dist = sugg.distance if sugg else {v: k for k, v in BUILD_FOR_DISTANCE.items()}.get(cfg.get("build"), "middle")
        why.append(f"{dist} (aptitude)")
    else:
        why.append(dist)
    style = str(g.get("style", "auto")).lower()
    if style not in STYLES:
        style = best_style(state)
        why.append(f"{style} (aptitude)")
    else:
        why.append(style)
    ground = str(g.get("ground", "auto")).lower()
    ground = ground if ground in ("turf", "dirt") else None
    if event and ground is None:
        ground = event.get("surface")
    variant = str(g.get("variant") or "") if event else ""
    if variant:
        why.append(variant)
    picked_all = bool(picked) and bool(picked.get("style")) and (
        bool(event) or all(picked.get(k) for k in ("type", "distance")))
    return Goal(kind, dist, style, ground, f"{kind.upper()}: " + ", ".join(why)
                + (" · picked for this run" if picked_all else ""), picked_all,
                event["key"] if event else None, variant,
                TRACK_IDS.get(str(event.get("track", "")).lower()) if event else None)


def pressure_cfg(cfg: dict) -> dict:
    """`stat_pressure:` when enabled, else {}."""
    sp = cfg.get("stat_pressure") or {}
    return sp if sp.get("enabled") else {}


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
    goal: Goal | None = None
    bands: dict[str, list] = field(default_factory=dict)   # per-run pressure bands (a PvP event's line)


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
    goal = run_goal(state, cfg, entry.get("goal"))
    bands: dict[str, list] = {}
    build = entry.get("build")
    if not build and (entry.get("goal") or {}).get("distance") in DISTANCES:
        # A distance picked for the run chooses the preset (its Stamina requirement).
        build = (_tc(cfg).get("build_for_distance") or BUILD_FOR_DISTANCE).get(goal.distance)
    name, base = preset(cfg, build)
    base = dict(base)
    pc = pressure_cfg(cfg)
    if pc:
        # Stat pressure: Speed within `speed_cap_margin` of its cap; Stamina = what the distance
        # needs (the build's value, a little less for backliners); Power / Wit targets are the
        # first pressure thresholds; SP by the run's goal (TT runs need far more than CM).
        base["speed"] = state.cap("speed") - pc.get("speed_cap_margin", 60)
        if goal.style in ("sashi", "oikomi"):
            base["stamina"] = base.get("stamina", 0) - pc.get("backliner_stamina_cut", 75)
        base["power"] = _first_threshold(pc.get("power"), base.get("power", 1100))
        base["wit"] = _first_threshold(pc.get("wit"), base.get("wit", 1000))
        sp_by = (cfg.get("goal") or {}).get("sp") or {}
        if goal.kind in sp_by:
            base["sp"] = sp_by[goal.kind]
        tt = (cfg.get("goal") or {}).get("tt") or {}
        if goal.kind == "tt" and tt:
            # Team Trials line: Speed near its cap, Stamina min-maxed for the distance (less for
            # backliners), Power / Wit / Guts thresholds moved to the TT values.
            for k in STATS:
                v = _per_distance(tt.get(k), goal.distance)
                if v is None:
                    continue
                if k == "stamina" and goal.style in ("sashi", "oikomi"):
                    v -= int(tt.get("backliner_stamina_cut", pc.get("backliner_stamina_cut", 75)))
                base[k] = v
                if k in ("power", "wit", "guts"):
                    bands[k] = _rethreshold(pc.get(k), v, {**pc, "guts_over": tt.get("guts_over", pc.get("guts_over", 0.3))})
        event = pvp_events(cfg).get(goal.event or "")
        if event:
            # The event guide's line for this style / variant: its Stamina is the requirement
            # (no backliner cut: the guides give per-style rows where it differs), its Power /
            # Wit / Guts are where those stats drop to their lower pressure band.
            line = event_line(event, goal.style, goal.variant)
            if "stamina" in line:
                base["stamina"] = line["stamina"]
            for k in ("power", "wit", "guts"):
                if k in line:
                    base[k] = line[k]
                    bands[k] = _rethreshold(pc.get(k), line[k], pc)
    over = entry.get("stats") or {}
    stats, clamped = {}, []
    for s in STATS:
        v = int(over.get(s, base.get(s, 0)) or 0)
        cap = state.cap(s)
        if v > cap:
            v, _ = cap, clamped.append(s)
        stats[s] = max(v, 0)
    sp = int(entry.get("sp", base.get("sp", DEFAULT_SP_TARGET)) or 0)
    return Targets(stats, max(sp, 0), name, source, reason, suggestion, clamped, goal, bands)


def _per_distance(v, distance: str) -> int | None:
    """A config value that is a number or {distance: number, default: number}."""
    if isinstance(v, dict):
        v = v.get(distance, v.get("default"))
    return int(v) if isinstance(v, (int, float)) else None


def _first_threshold(bands, default: int) -> int:
    """First numeric `upto` of a pressure band list ([[1100, 0.9], [1300, 0.55], [null, 0.15]])."""
    for b in bands or ():
        if isinstance(b, (list, tuple)) and b and isinstance(b[0], (int, float)):
            return int(b[0])
    return int(default)


def _rethreshold(bands, upto: int, pc: dict) -> list:
    """Move a stat's first pressure threshold to `upto` (an event's requirement), dropping later
    thresholds it passes. A flat weight (Guts) becomes [[upto, w], [null, guts_over]]."""
    if isinstance(bands, (int, float)) or not bands:
        w = float(bands if isinstance(bands, (int, float)) else 0.45)
        return [[upto, w], [None, pc.get("guts_over", 0.3)]]
    out = [[upto, bands[0][1]]]
    for u, w in bands[1:]:
        if u is None or (isinstance(u, (int, float)) and u > upto):
            out.append([u, w])
    return out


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


def pressure_weight(stat: str, value: float, target: float, pc: dict) -> float:
    """Marginal weight of a stat point under stat pressure (config `stat_pressure`), default
    Speed > Stamina up to required > Power to 1100 > Wit to 1000 > Power to 1300 > Guts >
    Wit past 1000 > Power past 1300. A stat's bands are [[upto, weight], ...] ("required" = the
    run's target, null = no end); a single number is one band. Band changes are smoothed over
    `blend` points around each threshold."""
    bands = pc.get(stat, 1.0)
    if isinstance(bands, (int, float)):
        return float(bands)
    ws = [float(w) for _, w in bands]
    ups = [target if u == "required" else u for u, _ in bands]
    half = max(pc.get("blend", 30), 1) / 2
    w = ws[0]
    for i, upto in enumerate(ups[:-1]):        # step from band i to band i+1 at its threshold
        if upto is not None:
            w += (ws[i + 1] - ws[i]) * smoothstep((value - (float(upto) - half)) / (2 * half))
    return w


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
    sp_spent: int = 0                  # SP already spent on skills this run
    sp_target_left: int = 0            # the SP budget less what's spent: what the projection must reach
    fixed: float = 0.0                 # each stat's sure gain from the run's forced races still to come

    def weight_at(self, stat: str, value: float) -> float:
        """Marginal weight of `stat` at `value` (weighted stat points per point)."""
        ln = self.lines[stat]
        tc = _tc(self.cfg)
        pc = pressure_cfg(self.cfg)
        if pc:
            fade = max((tc.get("taper") or {}).get("cap_fade", 40), 1)
            if value >= ln.cap:
                return 0.0
            bands = self.targets.bands.get(stat)
            pcs = {**pc, stat: bands} if bands else pc
            return pressure_weight(stat, value, ln.target, pcs) * min(1.0, (ln.cap - value) / fade) * ln.boost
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
        """Marginal weight of one more point now. A point trained now lands on top of the sure
        gains still to come (`fixed`: forced races and the events after them), so the taper and
        the cap are read there."""
        return self.weight_at(stat, self.lines[stat].value + self.fixed)

    def value(self, stat: str, delta: float) -> float:
        """Value of +delta (or -delta) of `stat` from its current value (plus the sure gains
        still to come): the integral of weight_at."""
        if not delta:
            return 0.0
        v0 = self.lines[stat].value + self.fixed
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
        if pressure_cfg(cfg) and s not in ("speed", "stamina"):
            boost = 1.0             # pressure bands already rank Power / Wit / Guts
        lines[s] = StatLine(s, cur, tgt, cap, pr, gl, int(round(ref)), pace, round(boost, 3))
    sp_left = curve.remaining(state.turn, "sp")
    sp_proj = int(round(state.skill_pts + sp_left))
    try:                               # SP spent on skills counts toward the budget
        from .skills import sp_spent
        spent = sp_spent(state)
    except Exception:                  # noqa: BLE001  (no master.mdb)
        spent = 0
    left = max(targets.sp - spent, 0)
    sp_mult = max(taper(sp_proj, max(left, 1), float("inf"), tc.get("taper") or {}), tc.get("sp_floor", 0.6))
    fixed = fixed_gains_left(state, cfg)[0] if tc.get("fixed_gains", True) else 0.0
    return StatModel(targets, lines, state.skill_pts, sp_proj, round(sp_mult, 3), state.turn, curve.source, cfg,
                     spent, left, round(fixed, 1))


# Stats (summed over the five) and SP from a race click to the next action: the race's rewards
# plus the fixed events right after it. Medians of the recorded runs at Race Bonus 25%
# (`races.rewards` / `races.year_end` in config.yaml override them).
RACE_REWARDS = {100: (16, 56), 200: (21, 43), 300: (14, 43), 400: (6, 37), 700: (8, 37), 800: (14, 37), 900: (14, 37)}
YEAR_END_GAINS = {24: (116, 178), 48: (212, 225), 72: (205, 266), 78: (125, 100)}
REFERENCE_RACE_BONUS = 25


def _pairs(table, default: dict) -> dict[int, tuple[float, float]]:
    if not table:
        return default
    return {int(k): (float(v.get("stats", 0)), float(v.get("sp", 0))) for k, v in table.items()}


def race_scale(state: RunState, cfg: dict) -> float:
    """The deck's Race Bonus against the reference the reward tables were measured at."""
    rb = getattr(state, "race_bonus", None)
    ref = (cfg.get("races") or {}).get("reference_race_bonus", REFERENCE_RACE_BONUS)
    return (1 + rb / 100) / (1 + ref / 100) if rb is not None else 1.0


def race_gains(state: RunState, cfg: dict, grade: int | None = None, turn: int | None = None) -> tuple[float, float]:
    """(stats summed over the five, SP) a won race brings with this deck: a year-end race
    by `turn` (24 / 48 / 72 / 78), else a career race by `grade` (100 = G1 ... 900 = debut)."""
    rc = cfg.get("races") or {}
    if turn in YEAR_END_GAINS:
        st, sp = _pairs(rc.get("year_end"), YEAR_END_GAINS).get(turn, YEAR_END_GAINS[turn])
    else:
        table = _pairs(rc.get("rewards"), RACE_REWARDS)
        st, sp = table.get(grade or 100, table.get(100, RACE_REWARDS[100]))
    k = race_scale(state, cfg)
    return st * k, sp * k


def objective_grade(program: int | None) -> int:
    """Grade of an objective race's program (G1 when unknown)."""
    if not program:
        return 100
    try:
        from .parse import default_master
        info = default_master().career_program(program)
    except Exception:              # noqa: BLE001  (no master.mdb)
        info = None
    return info[3] if info and info[3] else 100


def fixed_gains_left(state: RunState, cfg: dict) -> tuple[float, float]:
    """(each stat's share, SP) the run still gets for sure from its forced races: the year-end
    races (24 / 48 / 72 and the final on 78) and the objective races from this turn on, with the
    fixed events after them. Wins assumed; stats split evenly over the five."""
    from . import calendar as cal
    st = sp = 0.0
    turn = state.turn
    raced = set(getattr(state, "race_turns", ()) or ())
    for t in YEAR_END_GAINS:
        if t >= turn and t not in raced:
            a, b = race_gains(state, cfg, turn=t)
            st, sp = st + a, sp + b
    progs = getattr(state, "objective_programs", {}) or {}
    for t in getattr(state, "objective_turns", ()) or ():
        if t >= turn and t not in raced and t not in YEAR_END_GAINS and t <= cal.LAST_TURN:
            a, b = race_gains(state, cfg, grade=objective_grade(progs.get(t)))
            st, sp = st + a, sp + b
    return st / len(STATS), sp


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
