"""Local Race Watch playback. Include display names but no trainer account IDs."""
import base64
import gzip
import io
import json
import math
import os
import struct
import time
import zlib
from pathlib import Path
from functools import lru_cache

from .parse import default_master
from .race_review import build_reviews, race_conditions
from .ttlog import replay_key, round_start

STYLES = {1: "Front", 2: "Pace", 3: "Late", 4: "End"}


@lru_cache(maxsize=1)
def _corners():
    try:
        path = Path(__file__).resolve().parents[1] / "data" / "race_corners.json"
        return json.loads(path.read_bytes())["courses"]
    except (OSError, ValueError, KeyError):
        return {}


def course_markers(distance, course_id):
    """Fixed course boundaries in metres. A runner's actual spurt is separate."""
    if not distance:
        return []
    marks = [dict(label="Pace Down break", at=distance*10/24),
             dict(label="Late race", at=distance*16/24),
             dict(label="Last spurt", at=distance*20/24)]
    turns = _corners().get(str(course_id))
    if turns and turns[0] == distance:
        _, c3, c4, straight = turns
        marks.extend([dict(label="C3", at=c3, end=c4), dict(label="C4", at=c4, end=straight)])
    return sorted(marks, key=lambda mark: mark["at"])


def _finish_distance(frames, runners):
    """Some room responses omit the course. Only infer a distance near a 100 m boundary."""
    for i, runner in enumerate(runners, 1):
        if runner["rank"] != 1:
            continue
        for a, b in zip(frames, frames[1:]):
            if a[0] <= runner["finish"] <= b[0]:
                f = (runner["finish"] - a[0]) / (b[0] - a[0])
                m = a[i][0] + f * (b[i][0] - a[i][0])
                distance = round(m / 100) * 100
                if 800 <= distance <= 4000 and abs(m - distance) < 3:
                    return distance
    return None


def match_clock(snapshot, races):
    """TopFinishTimeRaw identifies the replay within the latest captured batch."""
    clock = (snapshot or {}).get("race")
    if not isinstance(clock, dict):
        return None
    current, finish = clock.get("time"), clock.get("finish")
    if not all(type(v) in (float, int) and 0 <= v < 3600 for v in (current, finish)) or not finish:
        return None
    matches = [i for i, race in enumerate(races)
               if any(h["rank"] == 1 and abs(h["finish"] - finish) < .001 for h in race["runners"])]
    if len(matches) != 1:
        return {"matched": False, "time": current}
    i = matches[0]
    return {"matched": True, "index": i, "time": min(current, races[i]["frames"][-1][0])}


def saved_replay(snapshot, folder=None):
    """Recover a missed UDP response from recent local HorseACT replays.

    Only the probe's clock can select a race. Never return the raw archive or
    assume the newest file is the one playing (especially in Team Trials).
    """
    if not match_clock(snapshot, []):
        return None
    folder = folder or Path.home() / "Documents" / "Saved races"
    cutoff = time.time() - 12 * 3600
    recent = []
    try:
        groups = [folder] + [p for p in folder.iterdir() if p.is_dir() and p.name != "API responses"]
    except OSError:
        return None
    for group in groups:
        try:
            with os.scandir(group) as entries:
                for entry in entries:
                    if not entry.name.lower().endswith(".json") or not entry.is_file(follow_symlinks=False):
                        continue
                    info = entry.stat()
                    if info.st_mtime >= cutoff and info.st_size <= 8_000_000:
                        recent.append((info.st_mtime, entry.path))
        except OSError:
            continue
    found = None
    for _, path in sorted(recent, reverse=True)[:32]:
        try:
            data = json.loads(Path(path).read_bytes())
            horses = data["raceHorse"]
            if not any(h["finishOrder"] == 0 and
                       abs(h["finishTimeRaw"] - snapshot["race"]["finish"]) < .001 for h in horses):
                continue
            start = {"race_horse_data_array": [h["responseHorseData"] for h in horses],
                     "race_instance_id": (data.get("raceInstanceMaster") or {}).get("id")}
            mode = "Champions Meeting" if data.get("raceType") == "Champions" else "Saved race"
            race = decode(data["simDataBase64"], start, default_master(), mode)
            if not match_clock(snapshot, [race])["matched"]:
                continue
            if found and found != race:
                return None
            found = race
        except (OSError, ValueError, KeyError, TypeError, AttributeError, struct.error, EOFError,
                zlib.error, RecursionError, OverflowError):
            continue
    return found


def decode(scenario, start, master, mode=None):
    """Global RaceSimulateData. Frame rows are [seconds, [metres, m/s, HP], ...]."""
    with gzip.GzipFile(fileobj=io.BytesIO(base64.b64decode(scenario))) as stream:
        raw = stream.read(4_000_001)
    if len(raw) > 4_000_000:
        raise ValueError("oversized race")
    offset = 0

    def take(fmt):
        nonlocal offset
        values = struct.unpack_from("<" + fmt, raw, offset)
        offset += struct.calcsize("<" + fmt)
        if not all(map(math.isfinite, values)):
            raise ValueError("invalid race value")
        return values

    def skip(size):
        nonlocal offset
        if size < 0 or offset + size > len(raw):
            raise ValueError("invalid block length")
        offset += size

    skip(take("i")[0])
    _, count, stride, result_size, pad, length, size = take("fiiiiii")
    if not (1 <= count <= 32 and stride == 12 and result_size == 31
            and 2 <= length <= 4096 and size == 4 + count * stride):
        raise ValueError("unsupported race layout")
    skip(pad)
    frames, samples = [], []
    for _ in range(length):
        t, = take("f")
        if t < 0 or (frames and t <= frames[-1][0]):
            raise ValueError("invalid race clock")
        row, flags = [t], []
        for _ in range(count):
            metres, speed, hp, rush, blocker = take("f2xHHbb")
            row.append([round(metres, 3), speed / 100, hp])
            flags.append((rush, blocker))
        frames.append(row)
        samples.append(flags)

    skip(take("i")[0])
    field = start.get("race_horse_data") or start.get("race_horse_data_array") or []
    gates = {h["frame_order"]: h for h in field if isinstance(h, dict) and "frame_order" in h}
    runners = []
    for gate in range(1, count + 1):
        rank, spurt, finish = take("i14xf5xf")
        h = gates.get(gate, {})
        name = (master.mob_names.get(h.get("mob_id")) or master.chara_names.get(h.get("chara_id"))
                or f"Runner {gate}")
        trainee = bool(h.get("single_mode_chara_id") and not h.get("trained_chara_id"))
        trainer = next((v.strip() for v in (h.get("trainer_name"), h.get("owner_trainer_name"))
                        if isinstance(v, str) and v.strip()), "")
        runners.append(dict(name=name, trainer=trainer, style=STYLES.get(h.get("running_style"), "—"),
                            trainee=trainee, mine=trainee or (mode == "Team Trials" and h.get("team_id") == 1),
                            rank=rank + 1, finish=finish,
                            spurt=round(spurt, 3) if spurt > 0 else None))

    skip(take("i")[0])
    records = []
    n_events, = take("i")
    if not 0 <= n_events <= 4096:
        raise ValueError("invalid race event count")
    for _ in range(n_events):
        size, = take("h")
        when, kind, params = take("fbb")
        if kind in (3, 4, 5, 6) and 0 <= when <= frames[-1][0]:
            if params < 0 or size < 6 + params * 4:
                raise ValueError("invalid race event size")
            records.append((when, kind, take(f"{params}i")))
            size -= 4 * params
        skip(size - 6)

    program = start.get("program_id")
    cid = (master.program_course_set.get(program) or start.get("race_course_set_id")
           or master.instance_course.get(start.get("race_instance_id")))
    course = master.program_course.get(program)
    if not course:
        course = master.course_sets.get(cid)
    title = mode or (course[0] if course and isinstance(course[0], str) else "Race")
    if course:
        title += f" · {course[1]} m · {'Turf' if course[2] == 1 else 'Dirt'}"
    distance = course[1] if course else _finish_distance(frames, runners)
    context = race_conditions(start, master.course_sets.get(cid))
    events = build_reviews(runners, gates, frames, samples, records, distance, master, context)
    race = dict(title=title, distance=distance, program=program if type(program) is int else 0,
                markers=course_markers(distance, cid), runners=runners, frames=frames, events=events)
    if mode == "Team Trials":
        race["trial"] = replay_key(scenario)
    return race


def career_review(result, races, revision):
    """Only link to a unique matching trainee in the result's own response."""
    matches = [(index, h["review"]) for index, race in enumerate(races or ())
               if race.get("program") == result["program"] and len(race["runners"]) == result["runners"]
               for h in race["runners"] if h["trainee"] and h["rank"] == result["finish"]]
    if len(matches) == 1:
        index, review = matches[0]
        return dict(revision=revision, index=index, activated=review["activated"], equipped=review["equipped"])
    return None


def _scenarios(body, parent=None, depth=0):
    """Match by packet layout, including replays nested under a mode or load response."""
    start = body.get("race_start_info") or body.get("race_start_params")
    if not start and (body.get("race_horse_data_array") or body.get("race_horse_data")):
        start = body
    start = start or parent
    if body.get("race_scenario"):
        result = body.get("race_result")
        room = isinstance(result, dict) and "room_id" in result
        race_info = result if room else body
        if race_info.get("race_instance_id") and isinstance(start, dict):
            start = dict(start, race_instance_id=race_info["race_instance_id"])
        yield start or body, body["race_scenario"], "Room match" if room else None
    if depth >= 4:
        return
    starts = body.get("race_start_params_array")
    for key, value in body.items():
        if isinstance(value, dict):
            yield from _scenarios(value, start, depth + 1)
        elif isinstance(value, list) and isinstance(key, str) and "race" in key:
            for i, item in enumerate(value):
                if not isinstance(item, dict):
                    continue
                if key == "race_result_array" and isinstance(starts, list) and item.get("race_scenario"):
                    yield round_start(starts, item, i) or {}, item["race_scenario"], "Team Trials"
                else:
                    yield from _scenarios(item, start, depth + 1)


def extract(body):
    races, seen = [], set()
    for start, scenario, mode in _scenarios(body):
        if not isinstance(start, dict) or not isinstance(scenario, (str, bytes)):
            continue
        if scenario in seen and mode != "Team Trials":
            continue
        try:
            races.append(decode(scenario, start, default_master(), mode))
            seen.add(scenario)
        except (ValueError, KeyError, TypeError, AttributeError, struct.error, OSError, EOFError, zlib.error):
            continue
    return races
