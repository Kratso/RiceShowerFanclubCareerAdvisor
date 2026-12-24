"""Build the table of recorded boards the multi-turn plan (gm/planner.py) samples from.

    py tools\\build_planner_boards.py captures            # writes data/planner_boards.json

A board is what one turn offered: per option its kind, its value (stats, SP, hints, bond ... over
the mean of the turn's two best non-Wit trainings, as gm.lookahead measures it), its fragment icon
and whether Progenitors was there. Real boards are kept whole because their icons cluster: x2 icons
come together, and nearly every board shows all three colours. Only those numbers are stored:
no trainee, card, turn or account.
"""
from __future__ import annotations

import argparse
import json
import random
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from gm.evaluate import advise  # noqa: E402
from gm.io import load_config  # noqa: E402
from gm.lookahead import gross  # noqa: E402
from gm.parse import default_master  # noqa: E402
from gm.runlog import read_packets, turn_decisions  # noqa: E402

KINDS = {"rest": "rest", "outing": "outing", "outing:goddess": "goddess", "wit": "wit"}
EXTRA_KEYS = ("race", "date", "mood")      # what races and outings are worth beside energy and shards


def board_of(state, cfg) -> list | None:
    """[[kind, value, icon colour ("" = none), shards, Progenitors there], ...] of one decision."""
    cmds = [c for c in state.commands if c.enabled]
    if state.wisdom_ready or state.absorbed_this_turn or sum(c.kind == "train" for c in cmds) < 5 \
            or any(c.objective for c in cmds) or not any(c.fragment for c in cmds):
        return None
    recs = [r for r in advise(state, cfg).ranked if r.command.kind != "infirmary"]
    main = sorted((gross(r) for r in recs if r.command.kind == "train" and r.command.id != "wit"), reverse=True)
    typical = sum(main[:2]) / 2
    if typical < 15:
        return None
    out = []
    for r in recs:
        c = r.command
        kind = "race" if c.kind == "race" else KINDS.get(c.id, "train")
        v = gross(r) + sum(r.breakdown.get(k, 0.0) for k in EXTRA_KEYS)
        out.append([kind, round(min(max(v / typical, 0.0), 2.0), 2), c.fragment.color.value[0] if c.fragment else "",
                    c.fragment.count if c.fragment else 0, int(any(s.is_ancestors for s in c.supports))])
    return sorted(out, key=lambda o: (o[0], -o[1]))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("dir", type=Path)
    ap.add_argument("--n", type=int, default=300, help="boards kept (a seeded sample)")
    ap.add_argument("--min-turn", type=int, default=13, help="skip the first turns (tiny trainings)")
    ap.add_argument("--out", type=Path, default=ROOT / "data" / "planner_boards.json")
    a = ap.parse_args(argv)
    cfg = load_config(None)
    cfg["planner"] = {}
    states = [d.state for d in turn_decisions(read_packets(a.dir, None)[0], default_master()) if d.turn >= a.min_turn]
    random.Random(1).shuffle(states)
    boards = []
    for s in states:
        b = board_of(s, cfg)
        if b:
            boards.append(b)
        if len(boards) >= a.n:
            break
    a.out.write_text(json.dumps({"boards": boards}, separators=(",", ":")) + "\n", encoding="utf-8")
    print(f"{len(boards)} boards from {len(states)} decisions -> {a.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
