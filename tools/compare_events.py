"""Milestone 5: the advisor's event choice vs the player's, on every recorded event screen.

    py tools\\compare_events.py captures                 # table + summary
    py tools\\compare_events.py captures --brief         # summary only
    py tools\\compare_events.py captures --no-table      # previews only (data/events.json not used)
    py tools\\compare_events.py captures --out docs\\x.md # also write Markdown

Walks requests and responses in timestamp order, like tools/compare.py. The decision state
is the last parsed response whose `unchecked_event_array[0]` is the event the player
answered (`{event_id, choice_number}` request); a preview response in between
(`choice_reward_array`) gives the exact outcomes, as it does in the live panel
(gm.events.EventTracker). Only events with 2+ choices are counted.

Caveat: data/events.json was harvested from these same captures, so "table" rows use
outcomes seen elsewhere in the recording (another career, or the same event on another
turn). It never contains the player's picks.
"""
from __future__ import annotations

import argparse
import sys
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import msgpack  # noqa: E402

from gm.evaluate import advise  # noqa: E402
from gm.events import EventTable, EventTracker, fill_choices, position  # noqa: E402
from gm.io import load_config  # noqa: E402
from gm.parse import default_master, parse_response  # noqa: E402


@dataclass
class Row:
    turn: int
    name: str
    story_id: int
    n: int
    source: str            # preview | table | none
    advisor: int | None
    player: int
    gap: float | None      # advisor's best score - the player's choice score
    effects: dict[int, str]
    energy: int = 0


def _ns(p: Path) -> int:
    try:
        return int(p.stem[:-1])
    except ValueError:
        return 0


def load(folder: Path, cfg: dict, table: EventTable, until: int | None = None) -> list[Row]:
    master = default_master()
    files = sorted((p for p in list(folder.glob("*R.msgpack")) + list(folder.glob("*Q.msgpack"))
                    if until is None or _ns(p) <= until), key=lambda p: (_ns(p), p.name))
    tracker = EventTracker()
    rows: list[Row] = []
    for p in files:
        try:
            o = msgpack.unpackb(p.read_bytes(), raw=False, strict_map_key=False)
        except Exception:   # noqa: BLE001
            continue
        if not isinstance(o, dict):
            continue
        if p.stem.endswith("R"):
            st = parse_response(o, master)
            if st is not None:
                if st.event is not None and st.event.is_choice:
                    fill_choices(st.event, None, table)
                tracker.state(st)
            else:
                tracker.preview(o.get("data") or {})
            continue
        if "choice_number" not in o or "event_id" not in o:
            continue
        st = tracker.last
        ev = st.event if st is not None else None
        if ev is None or ev.event_id != o["event_id"] or not ev.is_choice:
            continue
        adv = advise(st, cfg).event
        scored = [r for r in adv.ranked if r.score is not None]
        best = scored[0] if scored else None
        mine = next((r for r in adv.ranked if r.number == o["choice_number"]), None)
        gap = (best.score - mine.score) if best and mine and mine.score is not None else None
        src = best.source if best else "none"
        rows.append(Row(st.turn, ev.name or str(ev.event_id), ev.story_id, ev.n_choices, src,
                        best.number if best else None, int(o["choice_number"]), gap,
                        {r.number: ", ".join(r.effects) or "?" for r in adv.ranked}, st.energy))
        tracker.last = None     # answered: the next response shows the next event / turn
    return rows


def report(rows: list[Row], brief: bool) -> str:
    out = []
    if not brief:
        out.append("| turn | energy | event | choices | source | advisor | player | gap | advisor's pick | player's pick |")
        out.append("|---:|---:|---|---:|---|---:|---:|---:|---|---|")
        for r in rows:
            mark = "" if r.advisor == r.player else " ✗"
            out.append(f"| {r.turn} | {r.energy} | {r.name} | {r.n} | {r.source} | {r.advisor or '–'}{mark} | {r.player} | "
                       f"{'' if r.gap is None else f'{r.gap:.0f}'} | {r.effects.get(r.advisor, '') if r.advisor else ''} | "
                       f"{r.effects.get(r.player, '')} |")
        out.append("")
    scored = [r for r in rows if r.advisor is not None]
    agree = sum(1 for r in scored if r.advisor == r.player)
    by = Counter(r.source for r in rows)
    out.append(f"Event screens with 2+ choices: {len(rows)}; with outcome data: {len(scored)} "
               f"({', '.join(f'{k} {v}' for k, v in sorted(by.items()))}).")
    if scored:
        out.append(f"Advisor = player: {agree}/{len(scored)} ({agree / len(scored):.0%}).")
        for src in ("preview", "table"):
            s = [r for r in scored if r.source == src]
            if s:
                a = sum(1 for r in s if r.advisor == r.player)
                out.append(f"  {src}: {a}/{len(s)} ({a / len(s):.0%})")
        top = sum(1 for r in scored if r.player == 1)
        out.append(f"Baseline 'always the top option': {top}/{len(scored)} ({top / len(scored):.0%}).")
        small = [r for r in scored if r.advisor != r.player and r.gap is not None and r.gap < 5]
        out.append(f"Disagreements: {len(scored) - agree}, of which {len(small)} are within 5 points (near ties); "
                   f"advisor = player or within 5 points: {agree + len(small)}/{len(scored)} "
                   f"({(agree + len(small)) / len(scored):.0%}).")
    missing = Counter(r.name for r in rows if r.advisor is None)
    if missing:
        out.append("No outcome data: " + ", ".join(f"{k} ×{v}" for k, v in missing.most_common()))
    return "\n".join(out)


def main(argv=None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")   # cp932 consoles can't print – / ✗
    ap = argparse.ArgumentParser()
    ap.add_argument("folder", type=Path)
    ap.add_argument("--config", type=Path)
    ap.add_argument("--brief", action="store_true")
    ap.add_argument("--no-table", action="store_true", help="use only the server previews")
    ap.add_argument("--until", type=int)
    ap.add_argument("--out", type=Path)
    a = ap.parse_args(argv)
    cfg = load_config(a.config)
    table = EventTable(None) if a.no_table else EventTable()
    rows = load(a.folder, cfg, table, a.until)
    text = report(rows, a.brief)
    print(text)
    if a.out:
        a.out.write_text(text + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
