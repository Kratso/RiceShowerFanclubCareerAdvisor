"""Reclaim only confirmed careers' raw captures in the desktop app's own folder.

After an event database refresh the report worker records the bounds of finished
careers. The sender can then check just the acknowledged ranges, even for an
offline backlog. Bounds narrow the search. They never authorize deleting a file.
Keep the boundaries after cleanup for stable report numbers and selective replay.
"""
from __future__ import annotations

import json
import re
import stat
from bisect import bisect_left, bisect_right
from pathlib import Path

import msgpack

from . import results
from .race_watch import _scenarios
from .reporting import FINAL_TURN, read_pair
from .runlog import CaptureFiles, _ns
from .sparks import write_json

INDEX = "capture-index.json"
PACKET = re.compile(r"[1-9][0-9]{0,19}[RQ]\.msgpack")
# A shared response may include career state as well as a roster, training
# progress, race replay or Team Trials. Only recognize ordinary career updates.
CAREER_FIELDS = frozenset("""
    chara_info home_info venus_data_set live_data_set command_result unchecked_event_array
    select_index not_down_parameter_info not_up_parameter_info race_condition_array
    race_start_info race_history reward_summary_info win_saddle_id_array race_reward_info event_effected_factor_array
""".split())
# Clicks also carry a standard request envelope. Unknown fields can indicate a
# different game mode even if it uses the same turn number.
REQUEST_FIELDS = frozenset("""
    button_info carrier device device_id device_name dmm_onetime_token dmm_viewer_id
    graphics_device_name ip_address keychain locale platform_os_version steam_id
    steam_session_ticket viewer_id single_mode_chara_id current_turn current_vital
    command_type command_id command_group_id select_id event_id chara_id choice_number
    is_short program_id gain_skill_info_array skill_id_array continue_type
""".split())


def load_index(home: Path) -> dict:
    """Fail closed on damaged history. Do not silently renumber later reports."""
    try:
        index = json.loads((home / "runs" / INDEX).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    if isinstance(index, dict):
        for run, item in index.items():
            if not (re.fullmatch(r"[1-9][0-9]{0,19}", run) and isinstance(item, dict)
                    and type(item.get("career")) is int and item["career"] > 0
                    and type(item.get("last")) is int and isinstance(item.get("starts"), list)
                    and item["starts"] and all(type(n) is int and 0 < n <= item["last"] for n in item["starts"])
                    and item["starts"] == sorted(set(item["starts"]))
                    and isinstance(item.get("turns"), list) and len(item["turns"]) == 2
                    and all(type(t) is int for t in item["turns"])
                    and 1 <= item["turns"][0] <= item["turns"][1] <= FINAL_TURN
                    and isinstance(item.get("milestones", {}), dict)
                    and all(k.isdigit() and isinstance(m, dict) for k, m in item.get("milestones", {}).items())
                    and item.get("state") in ("ready", "cleaning", "cleaned")):
                break
        else:
            return index
    raise ValueError(f"Damaged {INDEX}. Check the saved career history before rebuilding.")


def remember(home: Path, index: dict, careers, starts: dict[int, str]) -> None:
    """Called only after the app has harvested the events from these captures."""
    by_run = {}
    for ns, run in sorted(starts.items()):
        by_run.setdefault(run, []).append(ns)
    # Discard stale ranges if a later scan can no longer identify a finish.
    index = {run: item for run, item in index.items() if item["state"] != "ready"}
    latest = max((c.first_ns for c in careers), default=0)
    for c in careers:
        # A player can leave the final skill shop open for hours. If the end
        # screen never arrived, wait for a later career before trusting turn 78.
        if (c.archived or not re.fullmatch(r"[1-9][0-9]{0,19}", c.run_id) or c.first_ns <= 0
                or not 1 <= c.turns[0] < FINAL_TURN or c.turns[1] > FINAL_TURN
                or not (c.final or (c.turns[1] == FINAL_TURN and c.last_ns < latest))):
            continue
        # Older decision logs predate yearly totals. Preserve only the two
        # measurements Past results uses, without rewriting the original logs.
        milestones = {t: {k: m[k] for k in ("stats", "wisdoms")} for t, m in c.milestones.items()}
        index[c.run_id] = dict(career=c.index, starts=by_run[c.run_id], last=c.last_ns,
                               turns=list(c.turns), milestones=milestones, state="ready")
    write_json(home / "runs" / INDEX, index)


def _saved(home: Path, run: str, item: dict) -> bool:
    """Require the matching intact report, page and usable decision analytics."""
    stem = f"career-{item['career']:02d}-{run}"
    md = home / "runs" / "report" / f"{stem}.md"
    pair = read_pair(home / "runs" / "feedback" / f"{stem}.json", md, run)
    if not pair:
        return False
    _, log, _, text = pair
    try:
        page = md.with_suffix(".html").read_text(encoding="utf-8")
        return (log.get("career") == item["career"] and log.get("turns") == item["turns"]
                and (not log.get("started") or log["started"] == results.started(item["starts"][0]))
                and log.get("game_database") is not False and results.record(log) is not None
                and text.startswith(f"# Career {item['career']}:".encode())
                and f"(run {run})".encode() in text.split(b"\n", 1)[0] and b"decision screens" in text
                and f"(run {run})" in page and page.rstrip().endswith("</html>"))
    except (OSError, ValueError, TypeError, KeyError, AttributeError, IndexError, OverflowError):
        return False


def _read(path: Path):
    try:
        info = path.lstat()
        if stat.S_ISREG(info.st_mode):
            obj = msgpack.unpackb(path.read_bytes(), raw=False, strict_map_key=False)
            if isinstance(obj, dict):
                return obj, info
    except (OSError, ValueError, TypeError, OverflowError, msgpack.UnpackException):
        pass
    return {}, None


def _owned(folder: Path, names: list[str], run: str):
    """Match requests only between two explicit states of the same career.
    A gap, malformed packet, unknown request or unrelated response breaks the chain.
    """
    turn = event = None
    pending = []
    for name in names:
        if not PACKET.fullmatch(name):
            turn = event = None
            pending.clear()
            continue
        path = folder / name
        data, info = _read(path)
        if name.endswith("Q.msgpack"):
            if (turn and data.keys() <= REQUEST_FIELDS and str(data.get("single_mode_chara_id", run)) == run
                    and (data.get("current_turn") == turn or ("current_turn" not in data and event
                                                              and data.get("event_id") == event))):
                pending.append((path, info))
                continue
        else:
            body = data.get("data", data)
            if isinstance(body, dict):
                chara = body.get("chara_info")
                if (isinstance(chara, dict) and str(chara.get("single_mode_chara_id")) == run
                        and type(chara.get("turn")) is int and 1 <= chara["turn"] <= FINAL_TURN):
                    yield from pending
                    pending.clear()
                    turn = chara.get("turn")
                    events = body.get("unchecked_event_array")
                    event = (events[0].get("event_id") if isinstance(events, list) and events
                             and isinstance(events[0], dict) else None)
                    if (any(isinstance(body.get(k), dict) for k in ("home_info", "venus_data_set"))
                            and all(k in CAREER_FIELDS or not v for k, v in body.items())
                            and next(_scenarios(body), None) is None):
                        yield path, info
                    continue
                if event and list(body) == ["choice_reward_array"] and pending:
                    pending.append((path, info))
                    continue
        turn = event = None
        pending.clear()


def cleanup(home: Path, confirmed: set[str], *, allowed=lambda run: True) -> int:
    """Run on the sender thread while the report builder is idle. No paths from JSON."""
    folder = home / "captures"
    if folder.resolve() != folder:
        return 0
    index = load_index(home)
    due = {run: item for run, item in index.items() if run in confirmed
           and item["state"] != "cleaned" and allowed(run) and _saved(home, run, item)}
    if not due:
        return 0
    files = CaptureFiles(folder)
    removed = 0
    for run, item in due.items():
        first = bisect_left(files.names, item["starts"][0], key=_ns)
        end = bisect_right(files.names, item["last"], key=_ns)
        owned = list(_owned(folder, files.names[first:end], run))
        if not owned and item["state"] == "ready":
            continue
        # A backlog can take time. Recheck the report and the live panel before
        # starting each career in case the user disabled sending in the meantime.
        if not allowed(run) or not _saved(home, run, item):
            continue
        # Commit replay boundaries *before* removing anything. A crash or locked
        # file must not turn a partial capture into a replacement decision log.
        item["state"] = "cleaning"
        write_json(home / "runs" / INDEX, index)
        retry = False
        # A locked request needs its neighboring response IDs on the retry.
        for path, before in sorted(owned, key=lambda pair: pair[0].name.endswith("R.msgpack")):
            try:
                now = path.lstat()
                if (now.st_ino, now.st_size, now.st_mtime_ns) != (before.st_ino, before.st_size, before.st_mtime_ns):
                    continue
                path.unlink()
                removed += 1
            except FileNotFoundError:
                pass
            except OSError:
                retry = True
                if path.name.endswith("Q.msgpack"):
                    break
        if not retry:
            item["state"] = "cleaned"
            write_json(home / "runs" / INDEX, index)
    return removed
