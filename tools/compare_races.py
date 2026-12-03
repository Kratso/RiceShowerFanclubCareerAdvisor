"""Milestone 6: race-entry and continue advice vs what the player did.

    py tools\\compare_races.py captures            # every race entry and race result
    py tools\\compare_races.py captures --brief    # summary only

Race entry: on each `{program_id, current_turn}` request on a turn with optional races on
offer, the advisor's ranked list (gm.racelist.rank_races) from the last parsed state vs the
program the player entered. Objective races (nothing to choose) are counted apart.

Continues: every response with a race replay is decoded (gm.racelist.race_result); after a
loss the next request is either `{continue_type, ...}` (retry) or anything else (accept). The
advisor's call (gm.racelist.continue_advice) is compared with it.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import msgpack

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from gm import racelist  # noqa: E402
from gm.io import load_config  # noqa: E402
from gm.parse import parse_response  # noqa: E402
from gm.races import RaceLog  # noqa: E402


def _ns(p: Path) -> int:
    try:
        return int(p.stem[:-1])
    except ValueError:
        return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("dir", type=Path)
    ap.add_argument("--config", type=Path)
    ap.add_argument("--brief", action="store_true")
    a = ap.parse_args(argv)
    cfg = load_config(a.config) if a.config else load_config()
    files = sorted(list(a.dir.glob("*R.msgpack")) + list(a.dir.glob("*Q.msgpack")), key=lambda p: (_ns(p), p.name))
    cur, races, last_turn = None, RaceLog(), None
    pending = None                      # (state, RaceResult, advice) waiting for the player's answer
    entry = {"n": 0, "top1": 0, "top3": 0, "objective": 0, "no_list": 0}
    cont = {"n": 0, "agree": 0}
    rows = []
    for p in files:
        try:
            data = msgpack.unpackb(p.read_bytes(), raw=False, strict_map_key=False)
        except Exception:               # noqa: BLE001
            continue
        if not isinstance(data, dict):
            continue
        if p.stem.endswith("Q"):
            if pending is not None and "current_turn" in data and "event_id" not in data:
                st, res, adv = pending
                retry = "continue_type" in data
                if "is_short" in data:
                    continue            # watching the replay: no answer yet
                cont["n"] += 1
                ok = adv[0] == retry
                cont["agree"] += ok
                rows.append(f"t{st.turn} continue: player {'retry' if retry else 'accept'}, advisor "
                            f"{'retry' if adv[0] else 'accept'}{'' if ok else ' **≠**'}: {adv[1]}")
                pending = None
            if "program_id" in data and cur is not None:
                pid = data["program_id"]
                if cur.turn in cur.objective_turns:
                    entry["objective"] += 1
                    continue
                ranked = racelist.rank_races(cur, cfg)
                if not ranked:
                    entry["no_list"] += 1
                    continue
                ids = [r.program for r in ranked]
                entry["n"] += 1
                entry["top1"] += ids[0] == pid
                entry["top3"] += pid in ids[:3]
                pick = next((r for r in ranked if r.program == pid), None)
                rows.append(f"t{cur.turn} race: player {pick.name if pick else pid}"
                            f"{'' if ids[0] == pid else ' **≠**'} | advisor: "
                            + "; ".join(f"{r.name} {r.grade} {r.value:.0f}" for r in ranked[:3]))
            continue
        races.feed(data)
        body = data.get("data", data)
        if isinstance(body, dict):
            res = racelist.race_result(body)
            if res is not None and cur is not None and pending is None:
                adv = racelist.continue_advice(cur, res, cfg)
                if adv is not None:
                    pending = (cur, res, adv)
        try:
            st = parse_response(data)
        except Exception:               # noqa: BLE001
            st = None
        if st is not None:
            races.apply(st)
            if last_turn is not None and st.turn < last_turn - 2:
                rows.append("--- new career")
            last_turn = st.turn
            cur = st
    if not a.brief:
        print("\n".join(rows))
    n = max(entry["n"], 1)
    print(f"Race entry: advisor's top race = player's on {entry['top1']}/{entry['n']} ({entry['top1'] / n:.0%}), "
          f"top 3 {entry['top3']}/{entry['n']}; {entry['objective']} objective races, {entry['no_list']} without a list")
    print(f"Continues: advisor = player on {cont['agree']}/{cont['n']} race losses")
    return 0


if __name__ == "__main__":
    sys.exit(main())
