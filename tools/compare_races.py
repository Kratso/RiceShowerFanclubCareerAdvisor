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


ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from gm.io import load_config  # noqa: E402
from gm.runlog import ContinueCall, NewCareer, RaceEntry, race_decisions, read_packets  # noqa: E402


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("dir", type=Path)
    ap.add_argument("--config", type=Path)
    ap.add_argument("--brief", action="store_true")
    ap.add_argument("--until", type=int, help="ignore capture files with a later timestamp (ns)")
    a = ap.parse_args(argv)
    cfg = load_config(a.config) if a.config else load_config()
    entry = {"n": 0, "top1": 0, "top3": 0, "objective": 0, "no_list": 0}
    cont = {"n": 0, "agree": 0}
    rows = []
    for x in race_decisions(read_packets(a.dir, a.until)[0], cfg):
        if isinstance(x, NewCareer):
            rows.append("--- new career")
        elif isinstance(x, ContinueCall):
            cont["n"] += 1
            ok = x.advice[0] == x.retry
            cont["agree"] += ok
            rows.append(f"t{x.turn} continue: player {'retry' if x.retry else 'accept'}, advisor "
                        f"{'retry' if x.advice[0] else 'accept'}{'' if ok else ' **≠**'}: {x.advice[1]}")
        elif isinstance(x, RaceEntry):
            if x.kind != "choice":
                entry[x.kind] += 1
                continue
            ids = [r.program for r in x.ranked]
            pid, pick = x.program, x.pick
            entry["n"] += 1
            entry["top1"] += ids[0] == pid
            entry["top3"] += pid in ids[:3]
            rows.append(f"t{x.turn} race: player {pick.name if pick else pid}"
                        f"{'' if ids[0] == pid else ' **≠**'} | advisor: "
                        + "; ".join(f"{r.name} {r.grade} {r.value:.0f}" for r in x.ranked[:3]))
    if not a.brief:
        print("\n".join(rows))
    n = max(entry["n"], 1)
    print(f"Race entry: advisor's top race = player's on {entry['top1']}/{entry['n']} ({entry['top1'] / n:.0%}), "
          f"top 3 {entry['top3']}/{entry['n']}; {entry['objective']} objective races, {entry['no_list']} without a list")
    print(f"Continues: advisor = player on {cont['agree']}/{cont['n']} race losses")
    return 0


if __name__ == "__main__":
    sys.exit(main())
