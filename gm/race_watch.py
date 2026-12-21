"""Local Race Watch playback. Include display names but no trainer account IDs."""
import base64
import gzip
import io
import math
import struct
import zlib

from .parse import default_master

STYLES = {1: "Front", 2: "Pace", 3: "Late", 4: "End"}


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
    frames = []
    for _ in range(length):
        t, = take("f")
        if t < 0 or (frames and t <= frames[-1][0]):
            raise ValueError("invalid race clock")
        row = [t]
        for _ in range(count):
            metres, speed, hp = take("f2xHH2x")
            row.append([round(metres, 3), speed / 100, hp])
        frames.append(row)

    skip(take("i")[0])
    field = start.get("race_horse_data") or start.get("race_horse_data_array") or []
    gates = {h["frame_order"]: h for h in field}
    runners = []
    for gate in range(1, count + 1):
        rank, finish = take("i23xf")
        h = gates.get(gate, {})
        name = (master.mob_names.get(h.get("mob_id")) or master.chara_names.get(h.get("chara_id"))
                or f"Runner {gate}")
        trainee = bool(h.get("single_mode_chara_id") and not h.get("trained_chara_id"))
        trainer = next((v.strip() for v in (h.get("trainer_name"), h.get("owner_trainer_name"))
                        if isinstance(v, str) and v.strip()), "")
        runners.append(dict(name=name, trainer=trainer, style=STYLES.get(h.get("running_style"), "—"),
                            trainee=trainee, rank=rank + 1, finish=finish))

    skip(take("i")[0])
    events = []
    for _ in range(take("i")[0]):
        size, = take("h")
        when, kind, params = take("fbb")
        if kind == 3 and params >= 2 and size >= 14:
            index, skill = take("ii")
            if 0 <= index < count:
                events.append([when, index, master.skill_names.get(skill) or f"Skill {skill}"])
            size -= 8
        skip(size - 6)

    course = master.program_course.get(start.get("program_id"))
    if not course:
        course = master.course_sets.get(master.instance_course.get(start.get("race_instance_id")))
    title = mode or (course[0] if course and isinstance(course[0], str) else "Race")
    if course:
        title += f" · {course[1]} m · {'Turf' if course[2] == 1 else 'Dirt'}"
    return dict(title=title, distance=course[1] if course else None,
                runners=runners, frames=frames, events=sorted(events))


def _scenarios(body, parent=None, depth=0):
    """Match by packet layout, including replays nested under a mode or load response."""
    start = body.get("race_start_info") or body.get("race_start_params")
    if not start and (body.get("race_horse_data_array") or body.get("race_horse_data")):
        start = body
    start = start or parent
    if body.get("race_scenario"):
        result = body.get("race_result")
        room = isinstance(result, dict) and "room_id" in result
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
                if (key == "race_result_array" and isinstance(starts, list)
                        and i < len(starts) and item.get("race_scenario")):
                    yield starts[i], item["race_scenario"], "Team Trials"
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
