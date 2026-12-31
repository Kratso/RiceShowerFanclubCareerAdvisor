"""Personal Team Trials form, weekly standings and official match scores.

The desktop already saves responses. Read them on demand, off the live event loop,
and combine them with live results (including feeds with saving switched off).
"""
import hashlib
import os
import statistics
import threading
from collections import defaultdict
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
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
    number: int | None
    total: int | None
    team_points: int
    outcome: str | None


@dataclass(frozen=True)
class Standing:
    week: str
    team_class: int | None
    best: int | None
    rank: int | None
    promotion: int | None
    keep: int | None
    demotion: int | None
    promotion_rank: int | None
    keep_rank: int | None
    demotion_rank: int | None
    score: int | None
    server_at: int | None
    bonus: int | None
    outcome: str | None


def _positive(data, key):
    value = data.get(key) if isinstance(data, dict) else None
    return value if type(value) is int and 0 < value < 2**31 else None


def _outcome(data, key):
    return {1: "Win", 2: "Loss", 3: "Draw"}.get(_positive(data, key))


def trial_view(body, records):
    # Login and profile responses can carry standings too. Only the stadium
    # menu and a confirmed match finish should bring the page to the front.
    if any(isinstance(r, Standing) and r.score for r in records):
        return "result"
    if _positive(body, "team_stadium_id") and "race_status" in body and "team_stadium_user" in body:
        return "tracker"
    return None


def _week(at):
    # Global Team Trials opens Monday at 15:00 UTC. Race sheets lack term_id.
    dt = datetime.fromtimestamp(at // 1_000_000_000, timezone.utc) - timedelta(hours=15)
    return (dt.date() - timedelta(days=dt.weekday())).isoformat()


def extract_history(packet):
    """The standings and final match bonus arrive separately from the race sheets."""
    body = packet.get("data", packet) if isinstance(packet, dict) else None
    records = extract_trials(body)
    if not isinstance(body, dict) or not ("border_line" in body or "total_score_info" in body):
        return records
    ranking = body.get("ranking")
    term = _positive(ranking, "term_id")
    if not term or len(str(term)) != 8:
        return records
    try:
        week = datetime.strptime(str(term), "%Y%m%d").date().isoformat()
    except ValueError:
        return records
    lines = body.get("border_line")
    total = body.get("total_score_info")
    bonus = total.get("all_race_result_score_bonus") if isinstance(total, dict) else None
    records.append(Standing(
        week, _positive(ranking, "team_class") or _positive(body.get("team_stadium_user"), "team_class"),
        _positive(ranking, "best_point"), _positive(ranking, "rank"),
        _positive(lines, "promotion_point"), _positive(lines, "keep_point"),
        _positive(lines, "demotion_point"), _positive(lines, "promotion_rank"),
        _positive(lines, "keep_rank"), _positive(lines, "demotion_rank"),
        _positive(total, "final_total_score"), _positive(packet.get("data_headers"), "servertime"),
        bonus if type(bonus) is int and bonus >= 0 else None, _outcome(body, "final_win_type")))
    return records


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
    team_points = sum(_positive(item, "score") or 0 for item in result.get("team_score_array") or ())
    return Trial(key, slot, runners, gates, _positive(result, "round"),
                 _positive(result, "team_total_score"), team_points, _outcome(result, "win_type"))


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


def _name(runner, master):
    card = runner.card_id
    return master.chara_names.get(card // 100) or master.card_names.get(card) or f"Card {card}"


def _form(key, starts, master, current, loaded):
    rows = [s.runners[key] for s in starts]
    runner = rows[-1]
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
    return dict(name=_name(runner, master), style=STYLES.get(runner.style, "—"), grade=grade(runner.grade),
                starts=len(rows), wins=sum(r.finish == 1 for r in rows), top3=sum(r.finish <= 3 for r in rows),
                place=round(statistics.mean(r.finish for r in rows), 1),
                base=round(statistics.mean(r.base for r in rows)), best=max(r.base for r in rows),
                score=round(statistics.mean(r.score for r in rows)),
                skills=round(statistics.mean(r.gold + r.white + r.unique for r in rows), 1),
                skill_points=round(statistics.mean(r.skill_base for r in rows)),
                recent=[r.base for r in rows[-5:]], lowest=lowest, compared=len(gaps),
                gap=gap, differences={k: round(statistics.mean(v)) for k, v in parts.items()},
                flag=flag, current=current, replay=replay)


def _lineup(races):
    return next((r for r in reversed(races) if len(r.runners) == 3), races[-1])


def _leaders(slots, master):
    rows = []
    for slot, races in slots.items():
        lineup = _lineup(races)
        builds = defaultdict(list)
        for race in races:
            for key, runner in race.runners.items():
                builds[key].append(runner)
        for key, starts in builds.items():
            runner = starts[-1]
            rows.append(dict(name=_name(runner, master), slot=slot, grade=grade(runner.grade),
                             style=STYLES.get(runner.style, "—"), current=key in lineup.runners,
                             starts=len(starts), wins=sum(r.finish == 1 for r in starts),
                             score=sum(r.score for r in starts), base=sum(r.base for r in starts)))
    return rows


def _key(record):
    return record if isinstance(record, Standing) else (record.slot, record.key)


def _breakdown(final, races, at, master, loaded):
    """Only attach a sheet whose round totals reconcile with the official score."""
    result = dict(at=final.server_at or at // 1_000_000_000, score=final.score, bonus=final.bonus,
                  outcome=final.outcome, best=final.best, rank=final.rank, rounds=[])
    if (len(races) != len(ttlog.DISTANCE) or len({r.slot for r in races}) != len(races)
            or not all(r.total for r in races) or final.bonus is None
            or sum(r.total for r in races) + final.bonus != final.score):
        return result
    for race in sorted(races, key=lambda r: r.number or 0):
        rows = []
        for key, r in sorted(race.runners.items(), key=lambda item: item[1].finish):
            replay = dict(trial=race.key, gate=race.gates[key]) if race.key in loaded else None
            rows.append(dict(name=_name(r, master), place=r.finish, base=r.base, score=r.score,
                             skills=r.gold + r.white + r.unique, replay=replay))
        result["rounds"].append(dict(slot=race.slot, score=race.total, team_points=race.team_points,
                                     outcome=race.outcome, runners=rows))
    return result


def summarize(observations, master, loaded=()):
    """Deduplicate before splitting by week or applying the recent-form limit."""
    slots = defaultdict(list)
    weeks = defaultdict(lambda: defaultdict(list))
    lines = defaultdict(list)
    seen = set()
    sheet_at, sheet, latest = None, [], None
    for at, record in sorted(observations, key=lambda pair: pair[0]):
        key = _key(record)
        if key in seen:
            continue
        seen.add(key)
        if isinstance(record, Standing):
            point = asdict(record)
            point.pop("bonus")
            point.pop("outcome")
            week = point.pop("week")
            point["at"] = point.pop("server_at") or at // 1_000_000_000
            lines[week].append(point)
            if record.score:
                latest = record, sheet, at
                sheet = []
        else:
            if at != sheet_at:
                sheet_at, sheet = at, []
            sheet.append(record)
            slots[record.slot].append(record)
            weeks[_week(at)][record.slot].append(record)
    periods = [dict(week=week, history=sorted(lines[week], key=lambda p: p["at"]),
                    runners=_leaders(weeks[week], master))
               for week in sorted(weeks.keys() | lines.keys(), reverse=True)]
    groups = []
    for slot in ttlog.DISTANCE.values():
        races = slots.get(slot, [])[-WINDOW:]
        if not races:
            continue
        lineup = _lineup(races)
        by_runner = defaultdict(list)
        for race in races:
            for key in race.runners:
                by_runner[key].append(race)
        rows = [_form(key, starts, master, key in lineup.runners, loaded) for key, starts in by_runner.items()]
        rows.sort(key=lambda r: (not r["current"], not r["flag"], -r["base"]))
        groups.append(dict(slot=slot, races=len(races), runners=rows))
    return dict(groups=groups, window=WINDOW, min_starts=MIN_STARTS,
                weeks=periods, runners=_leaders(slots, master),
                latest=_breakdown(*latest, master, loaded) if latest else None)


def _read(path, size):
    with path.open("rb") as f:
        raw = f.read(size)
    if (b"border_line" not in raw and b"total_score_info" not in raw
            and (b"race_start_params_array" not in raw or b"race_result_array" not in raw)):
        return []
    return extract_history(msgpack.unpackb(raw, raw=False, strict_map_key=False))


class TrialHistory:
    def __init__(self):
        self._live = {}
        self._cache = {}
        self._lock = threading.Lock()
        self._scan_lock = threading.Lock()

    def observe(self, trials, at):
        with self._lock:
            for trial in trials:
                self._live.setdefault(_key(trial), (at, trial))

    def _recordings(self, folder):
        # Reuse projections for unchanged files. Keep no packet bodies or names.
        cache = {}
        try:
            with os.scandir(folder) as entries:
                for entry in entries:
                    name = entry.name
                    if not name.endswith("R.msgpack") or not name[:-9].isdigit() or len(name) > 29:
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

    def scan(self, captures):
        with self._scan_lock:
            return self._recordings(captures)

    def snapshot(self, captures=None, loaded=()):
        # A live-only snapshot must never wait for the initial disk scan.
        records = self.scan(captures) if captures else []
        with self._lock:
            records.extend(self._live.values())
        return summarize(records, default_master() if records else None, loaded)
