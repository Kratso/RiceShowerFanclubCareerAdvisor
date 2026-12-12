"""The final screen's rating (gm.rating, gm.serialize.final_dict) vs the real end screen.

    py tools\\compare_rating.py captures

Per career, the last final-phase state (after the shop's confirms) is estimated with the
evolutions the pick can still take, and compared with `rank_score` of the career's
`single_mode_finish_common`. Also the prediction at the GM race result (the activity list
bought, then the evolutions), to see how far ahead the screen can tell.
"""
from __future__ import annotations

import argparse
import statistics
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from capture.source import EventTracker, parse_packet  # noqa: E402
from gm.evaluate import advise  # noqa: E402
from gm.io import load_config  # noqa: E402
from gm.parse import default_master  # noqa: E402
from gm.runlog import read_packets  # noqa: E402
from gm.serialize import final_dict  # noqa: E402


def predicted(f: dict, key: str = "activity") -> int:
    L = f[key]
    return (L.get("with_evolutions") or L)["score"]


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("dir", type=Path)
    ap.add_argument("--until", type=int, help="ignore capture files with a later timestamp (ns)")
    a = ap.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    if not default_master().skill_grade:
        print("needs master.mdb")
        return 1
    cfg = load_config()
    packets, _ = read_packets(a.dir, a.until)
    tracker = EventTracker()
    first = last = None
    rows = []
    for p in packets:
        if p.kind != "R":
            continue
        ev = parse_packet(p.data, "compare", tracker)
        if ev.kind == "finish" and ev.finish:
            real = ev.finish
            if last is not None:
                rows.append((real["name"], real["grade"], real["rank_score"], last, first))
            first = last = None
            continue
        st = ev.state
        if st is None or not st.final_phase:
            continue
        f = final_dict(st, advise(st, cfg))
        if f is None:
            continue
        if first is None:
            first = (f["activity"].get("with_evolutions") or f["activity"])
        last = (f["activity"].get("with_evolutions") or f["activity"])
    if not rows:
        print("no career with both a final phase and an end screen")
        return 0
    err, early, hit = [], [], 0
    print(f"{'trainee':28} {'real':>13} {'final screen':>16} {'err':>5}   at the race result")
    for name, grade, real, last, first in rows:
        e = last["score"] - real
        err.append(e)
        hit += last["grade"] == grade
        early.append(first["score"] - real)
        print(f"{name[:28]:28} {grade:>5} {real:>7,} {last['grade']:>5} {last['score']:>8,} {e:>+5}"
              f"   {first['grade']:>5} {first['score']:>7,} ({first['score'] - real:+})")
    print(f"\n{len(rows)} careers · grade right {hit}/{len(rows)} ({100 * hit / len(rows):.0f}%) · "
          f"error mean {statistics.mean(err):+.0f}, mean |err| {statistics.mean(abs(x) for x in err):.0f}, "
          f"worst {max(err, key=abs):+} · at the race result mean |err| {statistics.mean(abs(x) for x in early):.0f} "
          f"(the player's buys differ from the list)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
