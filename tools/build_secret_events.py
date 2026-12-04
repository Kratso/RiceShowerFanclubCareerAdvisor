"""Add every character's secret events to data/events.sqlite (table `secret_events`).

    py tools\\build_secret_events.py                 # fetch GameTora's data files once, rebuild the table
    py tools\\build_secret_events.py --from DIR      # use files saved earlier in DIR instead of fetching

Source: GameTora (gametora.com/umamusume), the training-event data its character pages load:
`training_events/char.*.json` (events per character) and `dict/evrew.*.json` (rewards). It
covers every character on the Japanese server too, so upcoming trainees are in before their
Global release. The file names carry a content hash: update FILES when GameTora rebuilds.

GameTora marks secret events with flag 16 = 1. Each is turned into the gm.characters format:

* race conditions (`win`, `obj_win`, `win_all`, the Triple Crown / Tiara and the spring /
  autumn senior sets) -> `win_all`: races on fixed turns (single_mode_program from master.mdb);
  a race open to both Classic and Senior with no year given -> {"any": [classic, senior]};
* `win_or` -> one {"any": [...]} requirement; `win_n_of` -> `win_count` with one reward tier;
* `ev_cn_on` (a choice in an earlier event) -> `unlock` {story, choice};
* anything else (fans, G1 counts, strategies, ...) -> kept with `unvalued` and the condition
  names: shown, not scored.

Event names come from master.mdb (text_data 181) by story id, so upcoming characters get
their names once the Global client has them. Hand entries in data/characters.json win over
these (same name).
"""
from __future__ import annotations

import argparse
import json
import re
import sqlite3
import sys
import urllib.request
from contextlib import closing
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from gm.eventdb import DB_PATH, connect  # noqa: E402
from gm.events import clean  # noqa: E402
from gm.master import resolve_path  # noqa: E402

BASE = "https://gametora.com/data/umamusume/"
FILES = {"char": "training_events/char.e0d97648.json", "evrew": "dict/evrew.587a1732.json"}
SOURCE = "GameTora training_events/char + dict/evrew, 2026-12-04"
REW_OFFSET = 36     # char.json reward numbers point 36 entries past their evrew entry (checked in CHECKS)
CHECKS = {   # story -> rewards, hand-checked on the character pages (Oguri Cap, Mr. C.B.)
    501006120: {"speed": 10, "stamina": 10, "sp": 30, "hints": [[201352, 1]]},
    501057118: {"speed": 25, "guts": 25, "sp": 20, "hints": [[202382, 2]]},
}

STAT = {"sp": "speed", "st": "stamina", "po": "power", "gu": "guts", "in": "wit"}
SETS = {   # GameTora set conditions -> race instances (|year: 2 Classic, 3 Senior)
    "triple_crown": ["100501", "101001", "101501"],
    "triple_tiara": ["100401", "100901", "101401"],
    "spring_triple_crown": ["100301", "100601", "101201|3"],
    "autumn_triple_crown_senior": ["101601|3", "101901|3", "102301|3"],
    "autumn_triple_crown_same_year": ["101601|3", "101901|3", "102301|3"],
}


def fetch(name: str, cache: Path | None) -> object:
    if cache:
        return json.loads((cache / Path(FILES[name]).name).read_text(encoding="utf-8"))
    req = urllib.request.Request(BASE + FILES[name], headers={"User-Agent": "gm-advisor data build"})
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.loads(r.read().decode("utf-8"))


class Races:
    """GameTora race instance ("101501" or "102301|2") -> requirement dicts, from master.mdb."""

    def __init__(self, mdb: Path):
        with closing(sqlite3.connect(f"file:{mdb.as_posix()}?mode=ro", uri=True)) as db:
            self.prog = {ri: (pid, m, h, perm) for pid, ri, m, h, perm in db.execute(
                "select id, race_instance_id, month, half, race_permission from single_mode_program "
                "where base_program_id = 0 order by id desc")}
            self.names = dict(db.execute('select "index", text from text_data where category = 28'))
            self.story = dict(db.execute('select "index", text from text_data where category = 181'))

    def req(self, code, objective: bool = False) -> dict | None:
        ri, _, year = str(code).partition("|")
        p = self.prog.get(int(ri))
        if p is None:
            return None
        pid, month, half, perm = p
        name = self.names.get(int(ri), f"race {ri}")
        years = [int(year)] if year else {1: [1], 2: [2], 4: [3]}.get(perm, [2, 3])
        reqs = []
        for y in years:
            label = name + ({1: " (Junior)", 2: " (Classic)", 3: " (Senior)"}[y] if perm == 3 or year else "")
            r = {"race": label, "program": pid, "turn": (y - 1) * 24 + (month - 1) * 2 + half}
            if objective:
                r["objective"] = True
            reqs.append(r)
        if len(reqs) == 1:
            return reqs[0]
        return {"race": f"{name} (Classic or Senior)", "any": reqs, "turn": reqs[-1]["turn"]}


def rewards(idx: list, ev: list) -> dict:
    """GameTora reward indexes -> gm.characters reward dict (the first outcome of a random one)."""
    out: dict = {}
    for i in idx:
        j = i - REW_OFFSET if isinstance(i, int) else -1
        r = ev[j] if 0 <= j < len(ev) else None
        if not r:
            continue
        t, v = r[0], r[1] if len(r) > 1 else None
        d = r[2] if len(r) > 2 else None
        if t == "di" and out:
            break
        n = int(m.group()) if isinstance(v, str) and (m := re.search(r"[-+]?\d+", v)) else 0
        if t in STAT:
            out[STAT[t]] = out.get(STAT[t], 0) + n
        elif t == "5s":
            out["all"] = out.get("all", 0) + n
        elif t == "pt":
            out["sp"] = out.get("sp", 0) + n
        elif t == "en":
            out["energy"] = out.get("energy", 0) + n
        elif t == "mo":
            out["mood"] = out.get("mood", 0) + n
        elif t == "sk" and isinstance(d, int):
            out.setdefault("hints", []).append([d, n or 1])
        elif t == "se" and isinstance(d, int) and not (len(r) > 3 and r[3]):   # r[3]: "(random)"
            out["status"] = d
    return out


def convert(chara: int, e: list, ev: list, races: Races) -> dict | None:
    flags = {f[0]: f[1] for f in e[3:] if isinstance(f, list) and len(f) >= 2}
    if flags.get(16) != 1:
        return None
    story = int(e[2])
    choices = e[1] if isinstance(e[1], list) else []
    se = {"story": story, "name": clean(races.story.get(story, "")) or f"Secret event {story}",
          "turn": flags.get(15), "rewards": rewards(choices[0][1] if choices else [], ev)}
    win_all, other, unvalued = [], [], []
    for c in flags.get(0) or ():
        kind, args = c[0], c[1:]
        if kind in ("win", "obj_win") and args:
            win_all.append(races.req(args[0], kind == "obj_win"))
        elif kind == "win_all" and args:
            win_all += [races.req(x) for x in args[0]]
        elif kind in SETS:
            win_all += [races.req(x) for x in SETS[kind]]
        elif kind == "win_or" and args:
            alts = [races.req(x) for x in args]
            if None not in alts:
                flat = [a for r in alts for a in (r.get("any") or [r])]
                win_all.append({"race": " or ".join(a["race"] for a in flat), "any": flat,
                                "turn": max(a["turn"] for a in flat)})
            else:
                win_all.append(None)
        elif kind == "win_n_of" and len(args) == 2:
            other.append(("win_count", [races.req(x) for x in args[1]], int(args[0])))
        elif kind == "ev_cn_on" and len(args) == 2:
            name = clean(races.story.get(int(args[0]), ""))
            se["unlock"] = {"story": int(args[0]), "choice": int(args[1]), "event": name}
        else:
            unvalued.append(kind)
    if None in win_all or any(None in o[1] for o in other):
        unvalued.append("unknown race")
    if unvalued:
        se["unvalued"] = sorted(set(unvalued))
    elif other:
        kind, reqs, n = other[0]
        se["win_count"] = reqs
        se["tiers"] = [[n, se.pop("rewards")]]
        if win_all:
            se["unvalued"] = ["win_n_of with other races"]
    elif win_all:
        se["win_all"] = win_all
    elif "unlock" not in se:
        se["unvalued"] = ["no condition"]
    return se


def build(char: list, ev: list, races: Races) -> list[tuple[int, int, str]]:
    rows = []
    for ch in char:
        chara = int(ch[0])
        for grp in ch[2:5]:
            for e in grp if isinstance(grp, list) else ():
                if isinstance(e, list) and e and isinstance(e[0], int) and len(e) > 3:
                    se = convert(chara, e, ev, races)
                    if se:
                        rows.append((chara, se["story"], json.dumps(se, ensure_ascii=False)))
    return rows


def main(argv=None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser()
    ap.add_argument("--from", dest="cache", type=Path, help="folder with char.*.json and evrew.*.json")
    ap.add_argument("--db", type=Path, default=DB_PATH)
    a = ap.parse_args(argv)
    races = Races(resolve_path())
    rows = build(fetch("char", a.cache), fetch("evrew", a.cache), races)
    got = {s: json.loads(d)["rewards"] if "rewards" in json.loads(d) else None for _, s, d in rows}
    for story, want in CHECKS.items():
        if got.get(story) != want:
            print(f"reward check failed for {story}: {got.get(story)} != {want} (GameTora changed its format?)")
            return 1
    with closing(connect(a.db, write=True)) as db:
        db.execute("delete from secret_events")
        db.executemany("insert into secret_events values (?, ?, ?, ?)", [(c, s, d, SOURCE) for c, s, d in rows])
        db.commit()
    valued = sum(1 for *_, d in rows if "unvalued" not in json.loads(d))
    print(f"{len(rows)} secret events for {len({r[0] for r in rows})} characters ({valued} valued) -> {a.db}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
