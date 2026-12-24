"""Compare the advisor's picks with what the player actually did, turn by turn.

    py tools\\compare.py captures                      # per-turn table + summary
    py tools\\compare.py captures --brief              # summary only
    py tools\\compare.py captures --out docs\\x.md      # also write the report as Markdown
    py tools\\compare.py captures --no-master          # formulas only (no card types / objectives)

A capture folder holds `<ns>Q.msgpack` requests and `<ns>R.msgpack` responses
(as `--source carrotblender --save` writes them). In timestamp order every request
is followed by its response, so the state the player decided on is the last parsed
response before the turn's action request:

* `{command_type, command_id, ...}`  train / outing / rest / infirmary
* `{program_id, current_turn}`        enter a race
* `{current_turn}` alone, answered by a response with `absorbed_this_turn` while the
  state before it was `wisdom_ready`: a Wisdom absorb. The decision state for that
  turn is then the pre-absorb state and the action is "absorb <colour> + <action>".
* `{event_id, choice_number, ...}`   event choice (listed, not scored here: see
  tools/compare_events.py, Milestone 5)

On a Wisdom-ready turn every option is "absorb <colour> + <action>" or
"hold + <action>". A new career (the turn number going backwards) starts a new
section. Any exception is printed and makes the exit code 1.
"""
from __future__ import annotations

import argparse
import sys
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from gm import plain  # noqa: E402
from gm.io import load_config  # noqa: E402
from gm.master import no_master  # noqa: E402
from gm.parse import default_master  # noqa: E402
from gm.runlog import (ACTION_KEYS, KIND_OF_TYPE, Decision, Row, action_of, evaluate,  # noqa: E402,F401
                       option_label, player_label, read_packets, turn_decisions)
from gm.runlog import turn_summary as summary  # noqa: E402,F401


def load(folder: Path, master, until: int | None = None) -> tuple[list[Decision], int]:
    """Walk the capture and return one Decision per turn (plus the number of files read).
    `until` ignores files with a later timestamp (to freeze a capture that is still growing).
    The walk itself is gm.runlog.turn_decisions (shared with the run report)."""
    packets, nfiles = read_packets(folder, until)
    return turn_decisions(packets, master), nfiles


def fmt_bd(bd: dict) -> str:
    return " ".join(f"{k}={v:+g}" for k, v in bd.items() if v)


def pct(t: tuple[int, int]) -> str:
    n, d = t
    return f"{n}/{d} ({n / d:.0%})" if d else "0/0"


def lead_table(rows: list[Row]) -> list[str]:
    """How often the player took the first pick, by its lead (the panel's confidence cue)."""
    by = {k: [] for k in ("close", "good", "clear")}
    for r in rows:
        if r.choices > 1:
            by[plain.level(r.ranked[0][1] - r.ranked[1][1])].append(r.player_rank == 0)
    return ["| confidence cue | turns | player took the first pick |", "|---|---:|---:|",
            *(f"| {plain.TEXT[k]} | {len(v)} | {pct((sum(v), len(v)))} |" for k, v in by.items()), ""]


def render(rows: list[Row], s: dict, brief: bool, top_gaps: int = 12) -> list[str]:
    L = []
    if not brief:
        L.append("| turn | player | rank | advisor top 3 | gap |")
        L.append("|---|---|---|---|---|")
        for r in rows:
            top3 = "; ".join(f"{lab} {sc:g}" for lab, sc, _ in r.ranked[:3])
            rank = "-" if r.player_rank is None else str(r.player_rank + 1)
            mark = "" if r.player_rank == 0 or r.choices <= 1 else " **≠**"
            L.append(f"| {r.d.turn} | {r.d.label}{mark} | {rank}/{r.choices} | {top3} | {r.gap:g} |")
        L.append("")
    L.append(f"- Decisions: {s['turns']} turns, {s['choices']} with a real choice (2+ options)")
    L.append(f"- Top-1 agreement: {pct(s['top1'])}")
    L.append(f"- Top-3 agreement: {pct(s['top3'])}")
    L.append(f"- Same action ignoring the absorb part: {pct(s['action_top1'])}")
    L.append(f"- Absorb-or-hold agreement on Wisdom-ready turns: {pct(s['absorb_turns'])}")
    L.append("")
    L += lead_table(rows)
    dis = sorted((r for r in rows if r.player_rank not in (0,) and r.choices > 1),
                 key=lambda r: (r.player_score is not None, r.gap), reverse=True)[:top_gaps]
    if dis:
        L.append(f"Biggest disagreements (top score − player's option score):")
        L.append("")
        for r in dis:
            top = r.ranked[0]
            L.append(f"- **t{r.d.turn}** player `{r.d.label}` vs advisor `{top[0]}`, gap {r.gap:g}")
            L.append(f"  - advisor: {top[1]:g} = {fmt_bd(top[2])}")
            if r.player_rank is not None:
                pl = r.ranked[r.player_rank]
                L.append(f"  - player:  {pl[1]:g} = {fmt_bd(pl[2])}")
            else:
                L.append("  - player's option is not in the advisor's list")
            if r.absorb_text:
                L.append(f"  - absorb text: {r.absorb_text}")
    return L


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("dir", type=Path)
    ap.add_argument("--config", type=Path)
    ap.add_argument("--no-master", action="store_true")
    ap.add_argument("--brief", action="store_true", help="summary only")
    ap.add_argument("--detail", action="store_true", help="print the full breakdown for every turn")
    ap.add_argument("--out", type=Path, help="write the report as Markdown")
    ap.add_argument("--until", type=int, help="ignore capture files with a later timestamp (ns)")
    a = ap.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    cfg = load_config(a.config)
    master = no_master() if a.no_master else default_master()
    try:
        decisions, nfiles = load(a.dir, master, a.until)
        rows = evaluate(decisions, cfg)
    except Exception:                       # noqa: BLE001
        print(traceback.format_exc())
        return 1
    s = summary(rows)
    lines = [f"# master.mdb: {'loaded' if master.available else 'not used'}; {nfiles} files, "
             f"{len(decisions)} decisions"] + render(rows, s, a.brief)
    if a.detail:
        for r in rows:
            lines.append(f"\n## t{r.d.turn} player {r.d.label}  events {r.d.events}")
            for lab, sc, bd in r.ranked:
                lines.append(f"  {lab:<30} {sc:>7g}  {fmt_bd(bd)}")
            if r.absorb_text:
                lines.append(f"  absorb: {r.absorb_text}")
    text = "\n".join(lines)
    print(text)
    if a.out:
        a.out.write_text(text + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
