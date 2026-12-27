"""Milestone 7: skill buys and evolutions vs what the player did.

    py tools\\compare_skills.py captures            # every buy, per career
    py tools\\compare_skills.py captures --brief    # summary only

Final buys: every `gain_skill_info_array` request on turn 78 of a career, merged, vs the
advisor's list (gm.skills.plan) for the SP the trainee had before the first of them.
Mid-run buys: whether each skill bought is in the advisor's end-of-run plan at that moment
(and whether the advisor said "buy now" that turn).
Evolutions: the `skill_id_array` pick vs the evolutions whose conditions are met.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from gm import skills  # noqa: E402
from gm.io import load_config  # noqa: E402
from gm.parse import default_master  # noqa: E402
from gm.runlog import EvoPick, FinalBuy, MidBuy, NewCareer, read_packets, skill_decisions  # noqa: E402


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("dir", type=Path)
    ap.add_argument("--config", type=Path)
    ap.add_argument("--brief", action="store_true")
    ap.add_argument("--until", type=int, help="ignore capture files with a later timestamp (ns)")
    a = ap.parse_args(argv)
    cfg = load_config(a.config) if a.config else load_config()
    m = default_master()
    if not m.skill_meta:
        print("needs master.mdb")
        return 1
    rows = []
    fin = {"careers": 0, "player": 0, "advisor": 0, "both": 0}
    mid = {"n": 0, "in_plan": 0, "said_now": 0}
    evo = {"n": 0, "agree": 0}
    name = lambda s: m.skill_names.get(s, str(s))     # noqa: E731
    records, unfollowed = skill_decisions(read_packets(a.dir, a.until)[0], cfg)
    for x in records:
        if isinstance(x, NewCareer):
            rows.append("--- new career")
        elif isinstance(x, FinalBuy):
            st, bought = x.state, x.bought
            adv = {o.id for o in x.advisor}
            both = adv & bought
            fin["careers"] += 1
            fin["player"] += len(bought)
            fin["advisor"] += len(adv)
            fin["both"] += len(both)
            rows.append(f"t78 final buy, {st.skill_pts} SP: {len(both)}/{len(bought)} of the player's skills in the "
                        f"advisor's {len(adv)}")
            if bought - adv:
                rows.append("    player only:  " + ", ".join(f"{name(s)} ({skills.price(s, st)})" for s in sorted(bought - adv)))
            if adv - bought:
                rows.append("    advisor only: " + ", ".join(f"{name(s)} ({skills.price(s, st)})" for s in sorted(adv - bought)))
        elif isinstance(x, MidBuy):
            ids, plan, now, adv = x.ids, x.plan, x.now, x.advice
            if adv is None:
                rows.append(f"t{x.state.turn} buy: skill advice unavailable")
                continue
            mid["n"] += len(ids)
            mid["in_plan"] += len(ids & plan)
            mid["said_now"] += len(ids & now)
            rows.append(f"t{x.state.turn} buy: " + ", ".join(
                f"{name(s)}{'' if s in plan else ' (not in plan)'}{' [now]' if s in now else ''}" for s in sorted(ids))
                + (f" | advisor now: {', '.join(o.name for o in adv.buy_now)}" if adv and adv.buy_now else ""))
        elif isinstance(x, EvoPick):
            evo["n"] += 1
            evo["agree"] += x.picked == x.ready
            rows.append(f"evolutions: player {[name(s) for s in x.picked]}, ready {[name(s) for s in x.ready]}")
    if not a.brief:
        print("\n".join(rows))
    print(f"Final buys: {fin['both']}/{fin['player']} of the player's skills in the advisor's list "
          f"({fin['both'] / max(fin['player'], 1):.0%}); advisor listed {fin['advisor']} over {fin['careers']} careers"
          + (f" ({unfollowed} buy screens skipped: career not captured before turn 78)" if unfollowed else ""))
    print(f"Mid-run buys: {mid['in_plan']}/{mid['n']} in the advisor's end plan, {mid['said_now']} flagged 'buy now' that turn")
    print(f"Evolutions: pick = the ready set on {evo['agree']}/{evo['n']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
