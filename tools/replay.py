"""Replay a capture folder through the parser and the advisor.

    py tools\\replay.py captures                 # one line per turn (and per absorb)
    py tools\\replay.py captures --all           # one line per parsed response
    py tools\\replay.py captures --no-master     # formulas only (as if master.mdb were missing)

Reads `<ns>R.msgpack` responses (plain msgpack, as `--source carrotblender --save`
writes them) in timestamp order. Every response is parsed; non-career packets
count as "skipped". Any exception is printed and makes the exit code 1.
"""
from __future__ import annotations

import argparse
import sys
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import msgpack  # noqa: E402

from gm.evaluate import advise  # noqa: E402
from gm.io import load_config  # noqa: E402
from gm.master import no_master  # noqa: E402
from gm.mechanics import Color  # noqa: E402
from gm.parse import default_master, parse_response  # noqa: E402

LETTER = {Color.RED: "R", Color.BLUE: "B", Color.YELLOW: "Y"}


def responses(folder: Path) -> list[Path]:
    def ns(p: Path) -> int:
        try:
            return int(p.stem[:-1])
        except ValueError:
            return 0
    return sorted(folder.glob("*R.msgpack"), key=lambda p: (ns(p), p.name))


def line(state, adv) -> str:
    lv = state.goddess_levels
    levels = f"B{lv[Color.BLUE]}/R{lv[Color.RED]}/Y{lv[Color.YELLOW]}"
    tree = "".join(LETTER[f.color] for f in state.tree).ljust(8, ".")
    icons = " ".join(f"{c.id[:3]}:{LETTER[c.fragment.color]}{'x2' if c.fragment.count > 1 else ''}"
                     for c in state.commands if c.fragment and c.enabled)
    flags = []
    if state.wisdom_ready:
        flags.append(f"WISDOM:{LETTER[state.wisdom_color]}" if state.wisdom_color else "WISDOM")
    if state.absorbed_this_turn:
        flags.append("absorbed")
    if state.objective_race_next_turn:
        flags.append("obj-next")
    best = adv.ranked[0].command.id if adv.ranked else "-"
    absorb = f" | {adv.absorb}" if adv.absorb else ""
    n = sum(1 for c in state.commands if c.enabled)
    return (f"t{state.turn:>2} {levels} tree {tree} {' '.join(flags):<16} cmds {n:>2} "
            f"best {best:<14} [{icons}]{absorb}")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("dir", type=Path)
    ap.add_argument("--all", action="store_true", help="print every parsed response, not one per turn")
    ap.add_argument("--no-master", action="store_true", help="ignore master.mdb (formula fallback)")
    ap.add_argument("--config", type=Path)
    a = ap.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")   # cp932 consoles can't print ≤ / ≈

    cfg = load_config(a.config)
    master = no_master() if a.no_master else default_master()
    print(f"# master.mdb: {'loaded ' + str(master.path) if master.available else 'not used (formula fallback)'}")
    files = responses(a.dir)
    parsed = skipped = errors = 0
    last_key = None
    for p in files:
        try:
            data = msgpack.unpackb(p.read_bytes(), raw=False, strict_map_key=False)
            state = parse_response(data, master) if isinstance(data, dict) else None
            if state is None:
                skipped += 1
                continue
            parsed += 1
            adv = advise(state, cfg)
        except Exception:                       # noqa: BLE001 – report every failure, keep going
            errors += 1
            print(f"ERROR {p.name}:\n{traceback.format_exc()}")
            continue
        key = (state.turn, state.absorbed_this_turn)
        if a.all or key != last_key:
            print(line(state, adv) + (f"  ({p.name})" if a.all else ""))
        last_key = key
    print(f"# {len(files)} responses: {parsed} parsed, {skipped} skipped (not a career packet), {errors} errors")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
