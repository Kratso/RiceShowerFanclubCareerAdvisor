"""Build data/events.sqlite (gm.eventdb): known events, published odds, outcomes seen.

    py tools\\build_event_db.py captures            # harvest previews and outcomes from the folder
    py tools\\build_event_db.py captures --check    # print what would change, write nothing
    py tools\\build_event_db.py                     # only (re)write the published odds

1. **events**: when an event with choices is on screen the client asks the server for a
   preview (`{event_id}` -> `choice_reward_array`). The preview has no story id, so it is
   matched to the last response's `unchecked_event_array[0]`. The newest preview of each
   story wins (stat amounts vary a little with support card bonuses). Rows with hand = 1
   are maintained by hand and never overwritten.
2. **odds**: the rows in ODDS below, rewritten on every run. Source: GameTora
   (gametora.com/umamusume, character pages), read by hand on 2026-12-04. GameTora prints
   "Randomly either (~NN%)" for only these two events; every other random choice on the
   site has no odds. Add rows when another source gives them.
3. **observed**: every random pick in the captures, with the outcome that happened
   (gm.eventdb.which_outcome on the state before and after the pick). Keyed by
   (run_id, capture time), so running this again on the same captures counts nothing twice.

Only story ids, names, effect numbers and a hash of the career id are kept: nothing from
the player or device.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from contextlib import closing
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from gm.eventdb import DB_PATH, connect, outcome_key, which_outcome  # noqa: E402
from gm.events import EventTable, EventTracker, choice_position, clean, fill_choices, gains  # noqa: E402
from gm.parse import default_master, parse_response  # noqa: E402
from gm.runlog import CaptureFiles, iter_packets  # noqa: E402

SOURCE = "GameTora, 2026-12-04"
ACUPUNCTURE = "Just an Acupuncturist, No Worries!"
FIVE_DOWN = ["stat:speed:-", "stat:stamina:-", "stat:power:-", "stat:guts:-", "stat:wit:-"]
FIVE_UP = [s[:-1] + "+" for s in FIVE_DOWN]

# (story, name, choice, outcome, pct, effects that tell the outcome apart)
ODDS = [
    # one copy per character: 501xxx720
    (-720, ACUPUNCTURE, 1, 1, 30, FIVE_UP),
    (-720, ACUPUNCTURE, 1, 2, 70, ["mood:mood:-", *FIVE_DOWN, "status:1"]),
    (-720, ACUPUNCTURE, 2, 1, 45, ["other:7:200352", "other:7:200382"]),
    (-720, ACUPUNCTURE, 2, 2, 55, ["energy:energy:-", "mood:mood:-"]),
    (-720, ACUPUNCTURE, 3, 1, 70, ["other:15:0", "max_energy:max_energy:+", "energy:energy:+"]),
    (-720, ACUPUNCTURE, 3, 2, 30, ["energy:energy:-", "mood:mood:-", "status:6"]),
    (-720, ACUPUNCTURE, 4, 1, 85, ["energy:energy:+", "mood:mood:+", "status:8"]),
    (-720, ACUPUNCTURE, 4, 2, 15, ["energy:energy:-", "mood:mood:-"]),
    # Bottomless Pit (Oguri Cap), bottom option
    (501006516, "Bottomless Pit", 2, 1, 90, ["energy:energy:+", "sp:sp:+"]),
    (501006516, "Bottomless Pit", 2, 2, 10, ["energy:energy:+", "sp:sp:+", "stat:speed:-", "stat:power:+", "status:4"]),
]


def harvest_previews(packets) -> dict[int, dict]:
    """story_id -> {"event_id", "n_choices", "choices", "seen"} from every preview."""
    out: dict[int, dict] = {}
    pending = None
    for pk in packets:
        if pk.kind != "R":
            continue
        d = pk.data.get("data")
        if not isinstance(d, dict):
            continue
        if "choice_reward_array" in d and pending:
            n = len((pending.get("event_contents_info") or {}).get("choice_array") or ())
            sid = int(pending.get("story_id") or 0)
            # select_index past the option count (e.g. "Those Who Ran Before": 1, 3, 6 for three
            # options) doesn't map to choice numbers: such previews are left out
            if n >= 2 and sid and max((c.get("select_index") or 0) for c in d["choice_reward_array"] or [{}]) <= n:
                arr = [{"select_index": c.get("select_index"),
                        "gain_param_array": [{k: g.get(k, 0) for k in
                                              ("display_id", "effect_value_0", "effect_value_1", "effect_value_2")}
                                             for g in gains(c)]}
                       for c in d["choice_reward_array"]]
                e = out.setdefault(sid, {"event_id": pending.get("event_id"), "n_choices": n, "seen": 0})
                e["choices"] = arr
                e["seen"] += 1
            continue
        if d.get("chara_info"):
            u = d.get("unchecked_event_array") or []
            pending = u[0] if u else None
    return out


def observe(packets, table: EventTable, master) -> list[tuple]:
    """(run_id, ns, story, choice, effects JSON, n) for every random pick whose outcome is clear."""
    tracker = EventTracker()
    rows, pick = [], None       # pick: (state before, EventChoice, ns)
    for pk in packets:
        o = pk.data
        if pk.kind == "R":
            st = parse_response(o, master)
            if st is None:
                tracker.preview(o.get("data") or {})
                continue
            if pick is not None and st.run_id == pick[0].run_id:
                before, ch, ns = pick
                i = which_outcome(ch, before, st)
                if i is not None:
                    run = hashlib.sha1(before.run_id.encode()).hexdigest()[:12]   # no raw career id in git
                    rows.append((run, ns, before.event.story_id, ch.number,
                                 json.dumps(sorted(outcome_key(ch.outcomes[i]))), len(ch.outcomes)))
            pick = None
            if st.event is not None and st.event.is_choice:
                fill_choices(st.event, None, table)
            tracker.state(st)
            continue
        if "choice_number" not in o or "event_id" not in o:
            continue
        st = tracker.last
        ev = st.event if st is not None else None
        if ev is None or ev.event_id != o["event_id"] or not ev.is_choice or not st.run_id:
            continue
        position = choice_position(ev, o["choice_number"])
        ch = next((c for c in ev.choices if c.number == position), None)
        if ch is not None and len(ch.outcomes) > 1:
            pick = (st, ch, pk.ns)
        tracker.last = None
    return rows


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("folder", type=Path, nargs="?")
    ap.add_argument("--db", type=Path, default=DB_PATH)
    ap.add_argument("--check", action="store_true")
    a = ap.parse_args(argv)
    master = default_master()
    with closing(connect(a.db, write=True)) as db:
        db.execute("delete from odds")
        db.executemany("insert into odds values (?, ?, ?, ?, ?, ?, ?)",
                       [(s, n, c, o, p, json.dumps(e), SOURCE) for s, n, c, o, p, e in ODDS])
        print(f"odds: {len(ODDS)} outcome rows ({SOURCE})")
        if a.folder:
            files = CaptureFiles(a.folder)
            old = {s: (h, seen) for s, h, seen in db.execute("select story, hand, seen from events")}
            found = harvest_previews(files.responses())
            added = updated = kept = 0
            for sid, e in sorted(found.items()):
                h, seen = old.get(sid, (0, 0))
                if h:
                    kept += 1
                    continue
                added += sid not in old
                updated += sid in old
                db.execute("insert or replace into events values (?, ?, ?, ?, ?, 0, ?)",
                           (sid, clean(master.story_names.get(sid, "")), e["event_id"], e["n_choices"],
                            max(seen, e["seen"]), json.dumps(e["choices"])))
            print(f"events: {len(found)} stories with a preview in {a.folder}: {added} new, {updated} refreshed, "
                  f"{kept} hand rows kept")
            if not a.check:
                db.commit()      # the observation walk reads the table through EventDB
            obs = observe(iter_packets(files, prefetch=True), EventTable(a.db), master)
            before = db.execute("select count(*) from observed").fetchone()[0]
            db.executemany("insert or ignore into observed values (?, ?, ?, ?, ?, ?)", obs)
            after = db.execute("select count(*) from observed").fetchone()[0]
            print(f"observed: {len(obs)} random picks with a clear outcome, {after - before} new; table has {after}")
        n = db.execute("select count(*) from events").fetchone()[0]
        print(f"events table has {n} stories")
        if a.check:
            db.rollback()
            print("--check: nothing written")
        else:
            db.commit()
            print(f"wrote {a.db}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
