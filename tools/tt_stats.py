"""Team Trials sessions in the captures, and what rating is worth in TT so far (gm.ttlog).

    py tools\\tt_stats.py captures            # per-session table + summary
    py tools\\tt_stats.py captures --runners  # plus every runner of ours

Writes runs/tt/sessions.jsonl (one line per session, opponents reduced to evaluation and
strength) and runs/tt/summary.json. Re-run after more TT sessions: the numbers firm up as the
team's evaluation changes.

The estimate of what +1,000 evaluation is worth assumes the offered opponents move with our
own evaluation (checked by `offered_gap` once sessions at several evaluations exist): then the
opponent bonus rises by `bonus_per_1000_opp_eval` on every bonus-eligible point. The team's
evaluation is the sum over its 15 members of rating x aptitude rate, so +1,000 rating on one
member is about +1,000 evaluation.
"""
from __future__ import annotations

import argparse
import json
import statistics
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from gm import ttlog  # noqa: E402
from gm.finish import grade  # noqa: E402
from gm.parse import default_master  # noqa: E402
from gm.runlog import read_packets  # noqa: E402


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("dir", type=Path)
    ap.add_argument("--runners", action="store_true")
    from gm.paths import ROOT as HOME
    ap.add_argument("--out", type=Path, default=HOME / "runs" / "tt")
    a = ap.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    m = default_master()
    ss = ttlog.sessions(read_packets(a.dir)[0], m if m.skill_grade else None)
    if not ss:
        print("no Team Trials session in the captures")
        return 0
    print(f"{'date':16} {'our eval':>9} {'opp eval':>9} {'str':>3} {'offered (strength: gap)':30} {'bonus':>7} {'wins':>4} {'score':>8}")
    for s in ss:
        off = " ".join(f"{k}:{ev - s.self_eval:+,}" for k, ev in sorted(s.offered))
        print(f"{time.strftime('%Y-%m-%d %H:%M', time.localtime(s.at / 1e9)):16} {s.self_eval:>9,} {s.opp_eval:>9,} "
              f"{s.opp_strength or '?':>3} {off:30} {('+%.1f%%' % (100 * s.opp_bonus)) if s.opp_bonus is not None else '?':>7} "
              f"{s.wins:>2}/5 {s.team_score:>8,}")
        if a.runners:
            for r in s.runners:
                print(f"    {r.distance:6} card {r.card_id} {grade(r.grade):>4} rating {r.rating or '?':>6} finish {r.finish:>2} "
                      f"· gold {r.gold} white {r.white} unique {r.unique} · skills {r.skill_base:,} of {r.base:,} base")
    sm = ttlog.summary(ss)
    base = statistics.mean(sum(r.base for r in s.runners) for s in ss)
    per1000 = sm["bonus_per_1000_opp_eval"]
    sm["points_per_1000_eval_per_session"] = None if per1000 is None else round(per1000 * base)
    print(f"\n{sm['sessions']} sessions at {len(sm['self_evals'])} team evaluation(s) "
          f"({', '.join(f'{e:,}' for e in sm['self_evals'])})")
    if per1000 is not None:
        print(f"opponent bonus: {100 * per1000:+.2f}% per +1,000 opponent evaluation "
              f"→ ≈{sm['points_per_1000_eval_per_session']:,} points per session for +1,000 evaluation "
              f"(our runners' base ≈{base:,.0f} per session)")
    for k, g in sm["offered_gap"].items():
        print(f"offered strength {k}: {g['mean']:+,} vs our evaluation ({g['min']:+,} .. {g['max']:+,}, n={g['n']})")
    if len(sm["self_evals"]) < 2:
        print("offered opponents vs our evaluation: needs sessions at more than one team evaluation")
    act = sm["activations_per_runner"]
    if act:
        print(f"per runner and race: {act['gold']} gold, {act['white']} white, {act['unique']} unique activations; "
              f"skills are {100 * sm['skill_share_of_base']:.0f}% of the base score")
    a.out.mkdir(parents=True, exist_ok=True)
    with open(a.out / "sessions.jsonl", "w", encoding="utf-8") as f:
        for s in ss:
            f.write(json.dumps(s.to_json(), ensure_ascii=False) + "\n")
    (a.out / "summary.json").write_text(json.dumps(sm, indent=2), encoding="utf-8")
    print(f"\nwritten: {a.out / 'sessions.jsonl'}, {a.out / 'summary.json'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
