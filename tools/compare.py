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
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import msgpack  # noqa: E402

import gm.evaluate as _ev  # noqa: E402
from gm.evaluate import advise  # noqa: E402
from gm.io import load_config  # noqa: E402
from gm.master import no_master  # noqa: E402
from gm.mechanics import Color  # noqa: E402
from gm.races import RaceLog  # noqa: E402
from gm.parse import COMMAND_IDS, OUTING_IDS, default_master, parse_response  # noqa: E402
from gm.state import RunState  # noqa: E402

ACTION_KEYS = ("command_type", "program_id", "event_id")
KIND_OF_TYPE = {7: "rest", 8: "infirmary"}


@dataclass
class Decision:
    career: int
    turn: int
    state: RunState
    action: str                       # command id: speed / rest / outing / outing:goddess / race ...
    absorbed: Color | None = None     # colour absorbed before the action (None = held / not ready)
    events: list[tuple[int, int]] = field(default_factory=list)   # (event_id, choice_number) during the turn
    note: str = ""

    @property
    def label(self) -> str:
        return player_label(self.state, self.action, self.absorbed)


def player_label(state: RunState, action: str, absorbed: Color | None) -> str:
    if absorbed is not None:
        return f"absorb {absorbed.value} + {action}"
    if state.wisdom_ready:
        return f"hold + {action}"
    return action


def action_of(q: dict) -> str | None:
    """Request -> command id (None for event choices / race steps / absorbs)."""
    if "command_type" in q:
        t, cid = q.get("command_type"), q.get("command_id")
        if t == 1:
            return COMMAND_IDS.get(cid, f"train:{cid}")
        if t == 3:
            return OUTING_IDS.get(q.get("command_group_id"), "outing")
        return KIND_OF_TYPE.get(t, f"cmd:{t}:{cid}")
    if "program_id" in q:
        return "race"
    return None


def _ns(p: Path) -> int:
    try:
        return int(p.stem[:-1])
    except ValueError:
        return 0


def option_label(rec, state: RunState, adv) -> str:
    """Label of a ranked option. Scorer v1 (no composites) is read from its absorb text,
    so the harness can replay the old code for the baseline."""
    if hasattr(_ev, "option_label"):
        return _ev.option_label(rec, state, adv)
    if not state.wisdom_ready:
        return rec.command.id
    text = adv.absorb or ""
    if text.startswith("Absorb "):
        return f"absorb {text.split()[1].lower()} + {rec.command.id}"
    return f"hold + {rec.command.id}"


def load(folder: Path, master, until: int | None = None) -> tuple[list[Decision], int]:
    """Walk the capture and return one Decision per turn (plus the number of files read).
    `until` ignores files with a later timestamp (to freeze a capture that is still growing)."""
    files = sorted((p for p in list(folder.glob("*R.msgpack")) + list(folder.glob("*Q.msgpack"))
                    if until is None or _ns(p) <= until), key=lambda p: (_ns(p), p.name))
    out: list[Decision] = []
    cur: RunState | None = None              # latest parsed state
    pre_absorb: RunState | None = None       # wisdom-ready state the turn's absorb was made from
    absorbed: Color | None = None
    events: list[tuple[int, int]] = []
    pending_q: dict | None = None
    career, last_turn, done_turn = 0, 0, None
    races = RaceLog()
    for p in files:
        data = msgpack.unpackb(p.read_bytes(), raw=False, strict_map_key=False)
        if not isinstance(data, dict):
            continue
        if p.stem.endswith("Q"):
            pending_q = data
            act = action_of(data)
            if "event_id" in data and "choice_number" in data:
                events.append((data["event_id"], data["choice_number"]))
            if act and cur is not None and cur.turn != done_turn:
                state = pre_absorb if (pre_absorb is not None and pre_absorb.turn == cur.turn) else cur
                out.append(Decision(career, cur.turn, state, act,
                                    absorbed if state is pre_absorb else None, list(events)))
                done_turn = cur.turn
            continue
        races.feed(data)
        state = parse_response(data, master)
        if state is None:
            continue
        races.apply(state)
        if state.turn < last_turn:
            career += 1
            done_turn = None
        if state.turn != last_turn:
            events = []
        last_turn = state.turn
        if (pending_q is not None and set(pending_q) & set(ACTION_KEYS) == set()
                and state.absorbed_this_turn and cur is not None and cur.wisdom_ready
                and cur.turn == state.turn):
            pre_absorb, absorbed = cur, cur.wisdom_color
        pending_q = None
        cur = state
    return out, len(files)


@dataclass
class Row:
    d: Decision
    ranked: list[tuple[str, float, dict]]
    player_rank: int | None
    player_score: float | None
    choices: int
    absorb_text: str | None

    @property
    def gap(self) -> float:
        if not self.ranked or self.player_score is None:
            return 0.0
        return round(self.ranked[0][1] - self.player_score, 1)


def evaluate(decisions: list[Decision], cfg: dict) -> list[Row]:
    rows = []
    for d in decisions:
        adv = advise(d.state, cfg)
        ranked = [(option_label(r, d.state, adv), r.score, r.breakdown) for r in adv.ranked]
        labels = [r[0] for r in ranked]
        rank = labels.index(d.label) if d.label in labels else None
        rows.append(Row(d, ranked, rank, ranked[rank][1] if rank is not None else None,
                        len(ranked), adv.absorb))
    return rows


def fmt_bd(bd: dict) -> str:
    return " ".join(f"{k}={v:+g}" for k, v in bd.items() if v)


def summary(rows: list[Row]) -> dict:
    real = [r for r in rows if r.choices > 1]
    wr = [r for r in real if r.d.state.wisdom_ready]

    def rate(rs, k):
        return (sum(1 for r in rs if r.player_rank is not None and r.player_rank < k), len(rs))

    def action_only(rs):
        n = sum(1 for r in rs if r.ranked and r.ranked[0][0].split(" + ")[-1] == r.d.action)
        return n, len(rs)

    def absorb_ok(rs):
        n = 0
        for r in rs:
            top = r.ranked[0][0] if r.ranked else ""
            n += (top.startswith("absorb")) == (r.d.absorbed is not None)
        return n, len(rs)
    return {"turns": len(rows), "choices": len(real), "top1": rate(real, 1), "top3": rate(real, 3),
            "action_top1": action_only(real), "absorb_turns": absorb_ok(wr)}


def pct(t: tuple[int, int]) -> str:
    n, d = t
    return f"{n}/{d} ({n / d:.0%})" if d else "0/0"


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
