"""TT activation data from captured Team Trials races -> data/tt_activation.json (gm.activation).

    py tools\\build_tt_activation.py captures

The course pool (track, distance, rotation, season, weather, going of every captured TT race)
and, per skill, (activations, Wit-weighted chances, eligible holders) over every runner of
those races. Skill ids, counts and courses only: nothing about the players.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from gm import activation  # noqa: E402
from gm.parse import default_master  # noqa: E402
from gm.runlog import read_packets  # noqa: E402


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("dir", type=Path)
    ap.add_argument("--out", type=Path, default=activation.DATA,
                    help="default: the shipped data/tt_activation.json (in a checkout, the same as the working folder's)")
    a = ap.parse_args(argv)
    m = default_master()
    if not m.skill_trigger:
        print("needs master.mdb")
        return 1
    data = activation.observe(read_packets(a.dir)[0], m)
    if not data["races"]:
        print("no Team Trials race in the captures")
        return 0
    data = {"built": time.strftime("%Y-%m-%d"), **data}
    a.out.write_text(json.dumps(data, separators=(",", ":")), encoding="utf-8")
    print(f"{data['races']} TT races, {len(data['skills'])} skills observed, pool "
          + ", ".join(f"{k} {len(v)}" for k, v in sorted(data["pool"].items())) + f" -> {a.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
