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

import msgpack

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from gm import skills  # noqa: E402
from gm.io import load_config  # noqa: E402
from gm.parse import default_master, parse_response  # noqa: E402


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
    m = default_master()
    if not m.skill_meta:
        print("needs master.mdb")
        return 1
    files = sorted(list(a.dir.glob("*R.msgpack")) + list(a.dir.glob("*Q.msgpack")), key=lambda p: (_ns(p), p.name))
    cur, last_turn, rows = None, None, []
    followed, unfollowed = set(), 0                   # careers seen before turn 78
    final = None                                      # (state before, bought ids) for this career
    fin = {"careers": 0, "player": 0, "advisor": 0, "both": 0}
    mid = {"n": 0, "in_plan": 0, "said_now": 0}
    evo = {"n": 0, "agree": 0}
    name = lambda s: m.skill_names.get(s, str(s))     # noqa: E731

    def close_final():
        nonlocal final
        if final is None:
            return
        st, bought = final
        adv = {o.id for o in skills.plan(st, cfg, st.skill_pts)}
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
        final = None

    for p in files:
        try:
            data = msgpack.unpackb(p.read_bytes(), raw=False, strict_map_key=False)
        except Exception:               # noqa: BLE001
            continue
        if not isinstance(data, dict):
            continue
        if p.stem.endswith("Q"):
            g = data.get("gain_skill_info_array")
            if g and cur is not None:
                ids = {x.get("skill_id") for x in g if isinstance(x, dict)}
                if data.get("current_turn", cur.turn) >= 78:
                    if cur.run_id not in followed or sum(skills.price(x, cur) for x in ids) > cur.skill_pts + 10:
                        unfollowed += 1           # a career whose turns weren't captured: no state to judge
                        continue
                    if final is None:
                        final = (cur, set())
                    final[1].update(ids)
                else:
                    adv = skills.advise(cur, cfg)
                    plan = {o.id for o in adv.end_plan} if adv else set()
                    now = {o.id for o in adv.buy_now} if adv else set()
                    mid["n"] += len(ids)
                    mid["in_plan"] += len(ids & plan)
                    mid["said_now"] += len(ids & now)
                    rows.append(f"t{cur.turn} buy: " + ", ".join(
                        f"{name(s)}{'' if s in plan else ' (not in plan)'}{' [now]' if s in now else ''}" for s in sorted(ids))
                        + (f" | advisor now: {', '.join(o.name for o in adv.buy_now)}" if adv and adv.buy_now else ""))
            if data.get("skill_id_array") and cur is not None:
                ready = {e.skill for e in skills.evolutions(cur) if e.ready}
                picked = set(data["skill_id_array"])
                evo["n"] += 1
                evo["agree"] += picked == ready
                rows.append(f"evolutions: player {[name(s) for s in picked]}, ready {[name(s) for s in ready]}")
            continue
        try:
            st = parse_response(data)
        except Exception:               # noqa: BLE001
            st = None
        if st is None:
            continue
        if (last_turn is not None and st.turn < last_turn - 2) or (final is not None and st.run_id != final[0].run_id):
            close_final()
            rows.append("--- new career")
        if final is not None and st.turn < 78:
            close_final()
        last_turn, cur = st.turn, st
        if st.turn < 78:
            followed.add(st.run_id)
    close_final()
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
