"""Aggregate observed deck-event rewards. Run python -m tools.build_chain_rewards captures."""
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

from capture.source import load_msgpack
from gm.calendar import SUMMER_TURNS, SWBC_TURN
from gm.parse import default_master


def build(folder, master):
    totals, counts = defaultdict(Counter), Counter()
    seen, turns = set(), set()
    pending = None
    for path in sorted(folder.glob("*R.msgpack")):
        try:
            data = load_msgpack(path)["data"]
            c = data["chara_info"]
            run, turn = c["start_time"], c["turn"]
        except (OSError, ValueError, KeyError, TypeError):
            continue
        if 1 < turn < SWBC_TURN and turn not in SUMMER_TURNS:
            turns.add((run, turn))
        if pending and data.get("select_index"):
            story, old = pending
            pending = None
            if old["start_time"] == run and old["turn"] == turn and (run, story) not in seen:
                seen.add((run, story))
                counts[story] += 1
                rewards = totals[story]
                for key in ("speed", "stamina", "power", "guts", "wiz", "skill_point", "vital"):
                    rewards[key] += c[key] - old[key]
                def hints(chara):
                    return {f'{h["group_id"]}/{h["rarity"]}': h["level"] for h in chara["skill_tips_array"]}
                before = hints(old)
                for key, level in hints(c).items():
                    rewards[key] += max(0, level - before.get(key, 0))
        if "unchecked_event_array" in data:
            pending = None
            events = data["unchecked_event_array"]
            if events:
                story = events[0]["story_id"]
                if any(story in master.support_chains.get(card["support_card_id"], {})
                       for card in c["support_card_array"]):
                    pending = story, c
    print(f"{len(seen)} deck events in {len(turns)} observed non-summer turns")
    return {str(s): dict(samples=counts[s], **{k: round(v / counts[s], 3)
                                             for k, v in sorted(row.items()) if v})
            for s, row in sorted(totals.items())}


if __name__ == "__main__":
    rewards = build(Path(sys.argv[1]), default_master())
    if not rewards:
        sys.exit("No matched chain events. Check the capture folder and master.mdb.")
    Path("data/chain_rewards.json").write_text(json.dumps(rewards, indent=2) + "\n", encoding="utf-8")
