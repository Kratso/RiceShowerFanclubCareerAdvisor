"""Build data/events.json: event choice outcomes harvested from captured previews (Milestone 5).

    py tools\\build_event_table.py captures            # merge every preview in the folder into data/events.json
    py tools\\build_event_table.py captures --check    # print what would change, write nothing

When an event with choices is on screen the client asks the server for a preview
(`{event_id}` -> `choice_reward_array`). The preview has no story id, so it is matched to
the last response's `unchecked_event_array[0]`. The newest preview of each story wins
(stat amounts vary a little with support card bonuses). Entries with `"hand": true` are
hand-maintained and never overwritten. Only story ids, names and effect numbers are kept:
nothing from the player or device.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import msgpack  # noqa: E402

from gm.events import TABLE_PATH, clean  # noqa: E402
from gm.parse import default_master  # noqa: E402


def _ns(p: Path) -> int:
    try:
        return int(p.stem[:-1])
    except ValueError:
        return 0


def harvest(folder: Path) -> dict[int, dict]:
    """story_id -> {"event_id", "choices", "seen"} from every preview in the folder."""
    out: dict[int, dict] = {}
    pending = None
    for p in sorted(folder.glob("*R.msgpack"), key=lambda p: (_ns(p), p.name)):
        try:
            o = msgpack.unpackb(p.read_bytes(), raw=False, strict_map_key=False)
        except Exception:   # noqa: BLE001 – a broken file is skipped
            continue
        d = o.get("data") if isinstance(o, dict) else None
        if not isinstance(d, dict):
            continue
        if "choice_reward_array" in d and pending:
            n = len((pending.get("event_contents_info") or {}).get("choice_array") or ())
            sid = int(pending.get("story_id") or 0)
            if n >= 2 and sid:
                arr = [{"select_index": c.get("select_index"),
                        "gain_param_array": [{k: g.get(k, 0) for k in
                                              ("display_id", "effect_value_0", "effect_value_1", "effect_value_2")}
                                             for g in c.get("gain_param_array") or ()]}
                       for c in d["choice_reward_array"]]
                e = out.setdefault(sid, {"event_id": pending.get("event_id"), "n_choices": n, "seen": 0})
                e["choices"] = arr
                e["seen"] += 1
            continue
        if d.get("chara_info"):
            u = d.get("unchecked_event_array") or []
            pending = u[0] if u else None
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("folder", type=Path)
    ap.add_argument("--table", type=Path, default=TABLE_PATH)
    ap.add_argument("--check", action="store_true")
    a = ap.parse_args(argv)
    table = json.loads(a.table.read_text(encoding="utf-8")) if a.table.is_file() else {}
    events = table.setdefault("events", {})
    master = default_master()
    found = harvest(a.folder)
    added = updated = kept = 0
    for sid, e in sorted(found.items()):
        key = str(sid)
        old = events.get(key)
        if old and old.get("hand"):
            kept += 1
            continue
        name = clean(master.story_names.get(sid, "")) or (old or {}).get("name", "")
        entry = {"name": name, "event_id": e["event_id"], "n_choices": e["n_choices"],
                 "seen": max(e["seen"], (old or {}).get("seen", 0)), "choices": e["choices"]}
        if old is None:
            added += 1
        elif old != entry:
            updated += 1
        events[key] = entry
    table["events"] = dict(sorted(events.items(), key=lambda kv: int(kv[0])))
    table.setdefault("note", "Event choice outcomes (Milestone 5). Harvested by tools/build_event_table.py "
                             "from server previews; entries with hand=true are maintained by hand. "
                             "Format = the server's choice_reward_array, decoded by gm/events.py.")
    print(f"{len(found)} stories with a preview in {a.folder}: {added} new, {updated} updated, {kept} hand entries kept; "
          f"table has {len(table['events'])}")
    if not a.check:
        a.table.write_text(json.dumps(table, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        print(f"wrote {a.table}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
