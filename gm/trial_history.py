"""Personal Team Trials form. Keep only the player's line scores in memory.

The desktop already saves responses. Read them on demand, off the live event loop,
and combine them with live results (including feeds with saving switched off).
"""
import hashlib
import os
import statistics
import threading
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path

import msgpack

from . import ttlog
from .finish import grade
from .parse import default_master
from .race_watch import STYLES

WINDOW = 30
MIN_STARTS = 3
MAX_BYTES = 8_000_000


@dataclass
class Trial:
    key: str
    slot: str
    runners: dict[bytes, ttlog.Runner]
    gates: dict[bytes, int]


def _digest(value):
    return hashlib.blake2s(repr(value).encode(), digest_size=16).digest()


def _build(horse, runner):
    # Retraining the same card or changing the style starts a new comparison.
    identity = horse.get("trained_chara_id")
    if not identity:
        stats = tuple(horse.get(k) for k in ("speed", "stamina", "pow", "guts", "wiz"))
        skills = sorted((s["skill_id"], s.get("level", 0)) for s in horse.get("skill_array") or ())
        identity = stats, skills
    return _digest((runner.card_id, runner.style, identity))


def _trial(start, result):
    slot = ttlog.DISTANCE.get(result.get("distance_type"))
    if not start or not slot:
        return None
    horses = {h["frame_order"]: h for h in start.get("race_horse_data_array") or ()}
    runners, gates = {}, {}
    for c in result.get("chara_result_array") or ():
        if c.get("team_id") != ttlog.OWN_TEAM:
            continue
        h = horses.get(c.get("frame_order"))
        if not h or h.get("team_id", ttlog.OWN_TEAM) != ttlog.OWN_TEAM or not h.get("card_id"):
            continue
        if (c.get("trained_chara_id") and h.get("trained_chara_id")
                and c["trained_chara_id"] != h["trained_chara_id"]):
            continue
        if not c.get("score_array") or not c.get("finish_order"):
            continue
        runner = ttlog.score_runner(h, c, slot)
        if 1 <= runner.finish <= 12:
            build = _build(h, runner)
            runners[build] = runner
            gates[build] = int(c["frame_order"])
    if not 1 <= len(runners) <= 3:
        return None
    # A reconnect can repeat an entire result with a different capture timestamp.
    key = ttlog.replay_key(result.get("race_scenario"))
    if not key:
        key = _digest((slot, start.get("random_seed"), start.get("race_instance_id"),
                       sorted((k, r.finish, r.score) for k, r in runners.items()))).hex()
    return Trial(key, slot, runners, gates)


def extract_trials(body):
    if not isinstance(body, dict):
        return []
    starts, results = body.get("race_start_params_array"), body.get("race_result_array")
    if not isinstance(starts, list) or not isinstance(results, list):
        return []
    out = []
    for i, result in enumerate(results):
        try:
            trial = _trial(ttlog.round_start(starts, result, i), result)
            if trial:
                out.append(trial)
        except (AttributeError, KeyError, TypeError, ValueError, OverflowError):
            continue  # An incomplete round must not hide the rest of the session.
    return out


def _form(key, starts, master, current, loaded):
    rows = [s.runners[key] for s in starts]
    runner = rows[-1]
    card = runner.card_id
    name = master.chara_names.get(card // 100) or master.card_names.get(card) or f"Card {card}"
    gaps, lowest = [], 0
    parts = defaultdict(list)
    for s in starts:
        others = [r for k, r in s.runners.items() if k != key]
        if len(others) == 2:
            own = s.runners[key]
            gaps.append(own.base - statistics.mean(r.base for r in others))
            lowest += own.base < min(r.base for r in others)
            parts["placement"].append(own.placement_base - statistics.mean(r.placement_base for r in others))
            parts["skills"].append(own.skill_base - statistics.mean(r.skill_base for r in others))
            parts["other"].append(gaps[-1] - parts["placement"][-1] - parts["skills"][-1])
    gap = round(statistics.mean(gaps)) if gaps else None
    flag = current and len(gaps) >= MIN_STARTS and lowest * 3 >= len(gaps) * 2 and gap < 0
    replay = next((dict(trial=s.key, gate=s.gates[key]) for s in reversed(starts) if s.key in loaded), None)
    return dict(name=name, style=STYLES.get(runner.style, "—"), grade=grade(runner.grade),
                starts=len(rows), wins=sum(r.finish == 1 for r in rows), top3=sum(r.finish <= 3 for r in rows),
                place=round(statistics.mean(r.finish for r in rows), 1),
                base=round(statistics.mean(r.base for r in rows)), best=max(r.base for r in rows),
                score=round(statistics.mean(r.score for r in rows)),
                skills=round(statistics.mean(r.gold + r.white + r.unique for r in rows), 1),
                skill_points=round(statistics.mean(r.skill_base for r in rows)),
                recent=[r.base for r in rows[-5:]], lowest=lowest, compared=len(gaps),
                gap=gap, differences={k: round(statistics.mean(v)) for k, v in parts.items()},
                flag=flag, current=current, replay=replay)


def summarize(observations, master, loaded=()):
    """Compare only complete three-runner lineups from the same race before bonuses."""
    slots = defaultdict(dict)
    for _, trial in sorted(observations, key=lambda pair: pair[0]):
        slots[trial.slot].setdefault(trial.key, trial)
    groups = []
    for slot in ttlog.DISTANCE.values():
        races = list(slots[slot].values())[-WINDOW:]
        if not races:
            continue
        lineup = next((r for r in reversed(races) if len(r.runners) == 3), races[-1])
        by_runner = defaultdict(list)
        for race in races:
            for key in race.runners:
                by_runner[key].append(race)
        rows = [_form(key, starts, master, key in lineup.runners, loaded) for key, starts in by_runner.items()]
        rows.sort(key=lambda r: (not r["current"], not r["flag"], -r["base"]))
        groups.append(dict(slot=slot, races=len(races), runners=rows))
    return dict(groups=groups, window=WINDOW, min_starts=MIN_STARTS)


def _read(path, size):
    with path.open("rb") as f:
        raw = f.read(size)
    if b"race_start_params_array" not in raw or b"race_result_array" not in raw:
        return []
    data = msgpack.unpackb(raw, raw=False, strict_map_key=False)
    return extract_trials(data.get("data", data)) if isinstance(data, dict) else []


class TrialHistory:
    def __init__(self):
        self._live = {}
        self._cache = {}
        self._lock = threading.Lock()
        self._scan_lock = threading.Lock()

    def observe(self, trials, at):
        with self._lock:
            for trial in trials:
                self._live.setdefault((trial.slot, trial.key), (at, trial))

    def _recordings(self, folder):
        # Reuse projections for unchanged files. Keep no packet bodies or names.
        cache = {}
        try:
            with os.scandir(folder) as entries:
                for entry in entries:
                    name = entry.name
                    if not name.endswith("R.msgpack") or not name[:-9].isdigit():
                        continue
                    try:
                        if not entry.is_file(follow_symlinks=False):
                            continue
                        stat = entry.stat(follow_symlinks=False)
                        if not 0 < stat.st_size <= MAX_BYTES:
                            continue
                        stamp = (int(name[:-9]), stat.st_size, stat.st_mtime_ns)
                        cache[stamp] = self._cache[stamp] if stamp in self._cache else _read(Path(entry.path), stamp[1])
                    except (OSError, ValueError, TypeError, OverflowError, msgpack.UnpackException):
                        continue
        except OSError:
            return []
        self._cache = cache
        return [(stamp[0], race) for stamp, races in cache.items() for race in races]

    def snapshot(self, captures=None, loaded=()):
        with self._scan_lock:
            records = self._recordings(captures) if captures else []
            with self._lock:
                records.extend(self._live.values())
            return summarize(records, default_master() if records else None, loaded)
