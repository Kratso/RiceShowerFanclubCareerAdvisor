"""Milestone 9: walk a capture folder into the decisions the player made, screen by screen.

A capture folder holds `<ns>Q.msgpack` requests (the player's clicks) and `<ns>R.msgpack`
responses (as `py -m gm.serve --source carrotblender --save captures` writes them). In
timestamp order every request follows the state it was made on, so each decision is paired
with the last parsed response before it. One walker per screen type:

* `turn_decisions`   main turns (train / rest / outing / infirmary / race, Wisdom absorb-or-hold)
* `event_decisions`  event choices with 2+ options
* `race_decisions`   optional race entries and continue-or-accept after a loss
* `skill_decisions`  skill buys (mid-run and the final turn-78 shop) and evolution picks

These are the loops of tools/compare.py, compare_events.py, compare_races.py and
compare_skills.py, moved here unchanged so the tools and the run report (gm.report) share
them; every record also carries the career's `run_id` and the request's timestamp `ns` so
the report can merge them per career, in order.
"""
from __future__ import annotations

import os
from collections import deque
from collections.abc import Iterable, Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

import msgpack

import gm.evaluate as _ev
from .evaluate import advise
from .bursts import BurstHistory
from .events import choice_position
from .mechanics import Color
from .parse import COMMAND_IDS, OUTING_IDS, default_master, parse_response
from .races import RaceLog
from .state import RunState

NEAR_TIE = 5.0          # a gap under this many scorer points is a near-tie, not a miss


# ---------------------------------------------------------------- packets

@dataclass
class Packet:
    ns: int
    kind: str           # "Q" request / "R" response
    data: dict


def _ns(name: str) -> int:
    try:
        return int(name[:-len("R.msgpack")])
    except ValueError:
        return 0


class CaptureFiles:
    """A fixed, ordered snapshot of filenames. Create full paths only as we read them."""
    def __init__(self, folder: Path, until: int | None = None):
        self.folder = Path(folder)
        try:
            names = os.listdir(self.folder)
        except (FileNotFoundError, NotADirectoryError):
            names = []
        self.names = sorted((n for n in names if n.endswith(("R.msgpack", "Q.msgpack"))
                             and (until is None or _ns(n) <= until)), key=lambda n: (_ns(n), n))

    def __len__(self) -> int:
        return len(self.names)

    def __iter__(self) -> Iterator[Path]:
        return (self.folder / n for n in self.names)

    def responses(self) -> Iterator[Packet]:
        paths = (self.folder / n for n in self.names if n.endswith("R.msgpack"))
        return iter_packets(paths, prefetch=True)

    def by_run(self, starts: dict[int, str], only: set[str]) -> dict[str, list[str]]:
        """Requests and previews follow the last decision state, even after its final turn."""
        groups = {run: [] for run in only}
        current = None
        # A boundary can outlive its response when a sent career was cleaned.
        changes = iter(sorted(starts.items()))
        change = next(changes, None)
        for name in self.names:
            ns = _ns(name)
            while change and (change[0] < ns or (change[0] == ns and name.endswith("R.msgpack"))):
                current = groups.get(change[1])
                change = next(changes, None)
            if current is not None:
                current.append(name)
        return groups


def capture_files(folder: Path, until: int | None = None) -> list[Path]:
    return list(CaptureFiles(folder, until))


def _read_ahead(files: Iterable[Path], read):
    """Overlap file opens on large scans. Keep at most four pending reads, in order."""
    limit = 4
    pending = deque()
    with ThreadPoolExecutor(max_workers=limit) as pool:
        for path in files:
            pending.append((path, pool.submit(read, path)))
            if len(pending) == limit:
                yield pending.popleft()
        yield from pending


def iter_packets(files: Iterable[Path], *, read=Path.read_bytes, prefetch=False) -> Iterator[Packet]:
    """Decode a snapshot of capture paths one file at a time, skipping bad or vanished files."""
    reads = _read_ahead(files, read) if prefetch else ((p, None) for p in files)
    for p, future in reads:
        try:
            raw = future.result() if future is not None else read(p)
            data = msgpack.unpackb(raw, raw=False, strict_map_key=False)
        except Exception:       # noqa: BLE001
            continue
        if isinstance(data, dict):
            yield Packet(_ns(p.name), p.stem[-1], data)


class Replay:
    """Re-iterable input for the four decision walkers, scoped to one career.

    Keep up to 16 MiB of the original MessagePack to avoid reopening small files on
    each pass. A long gap between careers can include many unrelated responses.
    Stream any overflow from disk instead of retaining the decoded archive.
    """
    def __init__(self, files: list[Path], budget: int = 16 * 1024 * 1024):
        self.files = files
        self.remaining = budget
        self.cache: dict[Path, bytes] = {}

    def _read(self, path: Path) -> bytes:
        if path in self.cache:
            return self.cache[path]
        raw = path.read_bytes()
        if len(raw) <= self.remaining:
            self.cache[path] = raw
            self.remaining -= len(raw)
        return raw

    def __iter__(self) -> Iterator[Packet]:
        return iter_packets(self.files, read=self._read)


def read_packets(folder: Path, until: int | None = None) -> tuple[list[Packet], int]:
    """Materialize packets for callers that need a list, plus the number of files seen."""
    files = CaptureFiles(folder, until)
    return list(iter_packets(files)), len(files)


def _packets(src) -> Iterable[Packet]:
    return iter_packets(CaptureFiles(src)) if isinstance(src, (str, Path)) else src


# ---------------------------------------------------------------- main turns (tools/compare.py)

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
    ns: int = 0

    @property
    def label(self) -> str:
        return player_label(self.state, self.action, self.absorbed)

    @property
    def run_id(self) -> str:
        return self.state.run_id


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


def turn_decisions(packets, master=None) -> list[Decision]:
    """One Decision per turn: the action request paired with the state it was made on.
    `{current_turn}` alone, answered by a response with `absorbed_this_turn` while the state
    before it was `wisdom_ready`, is a Wisdom absorb: the decision state is then the
    pre-absorb state and the action "absorb <colour> + <action>"."""
    master = master or default_master()
    out: list[Decision] = []
    cur: RunState | None = None              # latest parsed state
    pre_absorb: RunState | None = None       # wisdom-ready state the turn's absorb was made from
    absorbed: Color | None = None
    events: list[tuple[int, int]] = []
    pending_q: dict | None = None
    career, last_turn, done_turn = 0, 0, None
    races = RaceLog()
    bursts = BurstHistory()
    for pk in _packets(packets):
        data = pk.data
        if pk.kind == "Q":
            pending_q = data
            act = action_of(data)
            if "event_id" in data and "choice_number" in data:
                ev = cur.event if cur else None
                pick = data["choice_number"]
                if ev and ev.event_id == data["event_id"]:
                    pick = choice_position(ev, pick)
                if pick is not None:
                    events.append((data["event_id"], pick))
            if act and cur is not None and cur.turn != done_turn:
                state = pre_absorb if (pre_absorb is not None and pre_absorb.turn == cur.turn) else cur
                out.append(Decision(career, cur.turn, state, act,
                                    absorbed if state is pre_absorb else None, list(events), ns=pk.ns))
                done_turn = cur.turn
            continue
        races.feed(data)
        state = parse_response(data, master)
        if state is None:
            continue
        races.apply(state)
        bursts.observe(state)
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
    return out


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


@dataclass
class Row:
    d: Decision
    ranked: list[tuple[str, float, dict]]
    player_rank: int | None
    player_score: float | None
    choices: int
    absorb_text: str | None
    reasons: list[list[str]] = field(default_factory=list)    # per ranked option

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
                        len(ranked), adv.absorb, [list(getattr(r, "reasons", []) or []) for r in adv.ranked]))
    return rows


def turn_summary(rows: list[Row]) -> dict:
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


# ---------------------------------------------------------------- events (tools/compare_events.py)

@dataclass
class EventRow:
    turn: int
    name: str
    story_id: int
    n: int
    source: str            # preview | table | none
    advisor: int | None
    player: int | None     # screen position, unknown when the reward ID cannot be mapped
    gap: float | None      # advisor's best score - the player's choice score
    effects: dict[int, str]
    energy: int = 0
    run_id: str = ""
    ns: int = 0
    ranked: list = field(default_factory=list)     # gm.events.ChoiceAdvice, best first
    state: RunState | None = None


def event_decisions(packets, cfg: dict, table=None, master=None) -> list[EventRow]:
    """Every answered event with 2+ choices. The decision state is the last parsed response
    whose event is the one answered; a preview response in between (`choice_reward_array`)
    gives the exact outcomes, as in the live panel (gm.events.EventTracker)."""
    from .events import EventTracker, fill_choices
    master = master or default_master()
    tracker = EventTracker()
    rows: list[EventRow] = []
    for pk in _packets(packets):
        o = pk.data
        if pk.kind == "R":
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
        player = choice_position(ev, int(o["choice_number"]))
        mine = next((r for r in adv.ranked if r.number == player), None)
        gap = (best.score - mine.score) if best and mine and mine.score is not None else None
        src = best.source if best else "none"
        rows.append(EventRow(st.turn, ev.name or str(ev.event_id), ev.story_id, ev.n_choices, src,
                             best.number if best else None, player, gap,
                             {r.number: ", ".join(r.effects) or "?" for r in adv.ranked}, st.energy,
                             st.run_id, pk.ns, list(adv.ranked), st))
        tracker.last = None     # answered: the next response shows the next event / turn
    return rows


# ---------------------------------------------------------------- races (tools/compare_races.py)

@dataclass
class RaceEntry:
    turn: int
    run_id: str
    ns: int
    program: int
    kind: str                       # "choice" | "objective" | "no_list"
    ranked: list = field(default_factory=list)     # gm.racelist.RaceOption, best first
    state: RunState | None = None

    @property
    def pick(self):
        return next((r for r in self.ranked if r.program == self.program), None)


@dataclass
class ContinueCall:
    turn: int
    run_id: str
    ns: int
    retry: bool                     # the player's answer
    advice: tuple[bool, str]        # (retry?, why)
    result: object = None           # gm.racelist.RaceResult
    state: RunState | None = None


@dataclass
class NewCareer:
    ns: int = 0


def race_decisions(packets, cfg: dict) -> list:
    """RaceEntry for every `{program_id}` request, ContinueCall for every answer after a lost
    race, NewCareer where the turn jumps back."""
    from . import racelist
    cur, races, last_turn = None, RaceLog(), None
    pending = None                      # (state, RaceResult, advice) waiting for the player's answer
    out: list = []
    for pk in _packets(packets):
        data = pk.data
        if pk.kind == "Q":
            if pending is not None and "current_turn" in data and "event_id" not in data:
                st, res, adv = pending
                retry = "continue_type" in data
                if "is_short" in data:
                    continue            # watching the replay: no answer yet
                out.append(ContinueCall(st.turn, st.run_id, pk.ns, retry, adv, res, st))
                pending = None
            if "program_id" in data and cur is not None:
                pid = data["program_id"]
                if cur.turn in cur.objective_turns:
                    out.append(RaceEntry(cur.turn, cur.run_id, pk.ns, pid, "objective", state=cur))
                    continue
                ranked = racelist.rank_races(cur, cfg)
                out.append(RaceEntry(cur.turn, cur.run_id, pk.ns, pid, "choice" if ranked else "no_list",
                                     ranked, cur))
            continue
        races.feed(data)
        body = data.get("data", data)
        if isinstance(body, dict):
            res = racelist.race_result(body)
            if res is not None and cur is not None and pending is None:
                adv = racelist.continue_advice(cur, res, cfg)
                if adv is not None:
                    pending = (cur, res, adv)
        try:
            st = parse_response(data)
        except Exception:               # noqa: BLE001
            st = None
        if st is not None:
            races.apply(st)
            if last_turn is not None and st.turn < last_turn - 2:
                out.append(NewCareer(pk.ns))
            last_turn = st.turn
            cur = st
    return out


# ---------------------------------------------------------------- skills (tools/compare_skills.py)

@dataclass
class FinalBuy:
    state: RunState                 # the state before the first turn-78 buy
    bought: set[int]
    advisor: list = field(default_factory=list)    # gm.skills.SkillOption: the plan for state.skill_pts
    ns: int = 0

    @property
    def run_id(self) -> str:
        return self.state.run_id


@dataclass
class MidBuy:
    state: RunState
    ids: set[int]
    plan: set[int]
    now: set[int]
    advice: object = None           # gm.skills.SkillAdvice
    ns: int = 0

    @property
    def run_id(self) -> str:
        return self.state.run_id


@dataclass
class EvoPick:
    state: RunState
    picked: set[int]
    ready: set[int]
    ns: int = 0

    @property
    def run_id(self) -> str:
        return self.state.run_id


def skill_decisions(packets, cfg: dict) -> tuple[list, int]:
    """FinalBuy / MidBuy / EvoPick / NewCareer records in order, and the number of turn-78 buy
    screens skipped because their career wasn't captured before turn 78. Needs master.mdb."""
    from . import skills
    cur, last_turn, out = None, None, []
    followed, unfollowed = set(), 0
    final: FinalBuy | None = None

    def close_final():
        nonlocal final
        if final is None:
            return
        final.advisor = skills.plan(final.state, cfg, final.state.skill_pts)
        out.append(final)
        final = None

    for pk in _packets(packets):
        data = pk.data
        if pk.kind == "Q":
            g = data.get("gain_skill_info_array")
            if g and cur is not None:
                ids = {x.get("skill_id") for x in g if isinstance(x, dict)}
                if data.get("current_turn", cur.turn) >= 78:
                    if cur.run_id not in followed or sum(skills.price(x, cur) for x in ids) > cur.skill_pts + 10:
                        unfollowed += 1           # a career whose turns weren't captured: no state to judge
                        continue
                    if final is None:
                        final = FinalBuy(cur, set(), ns=pk.ns)
                    final.bought.update(ids)
                else:
                    adv = skills.advise(cur, cfg)
                    plan = {o.id for o in adv.end_plan} if adv else set()
                    now = {o.id for o in adv.buy_now} if adv else set()
                    out.append(MidBuy(cur, ids, plan, now, adv, pk.ns))
            if data.get("skill_id_array") and cur is not None:
                ready = {e.skill for e in skills.evolutions(cur) if e.ready}
                out.append(EvoPick(cur, set(data["skill_id_array"]), ready, pk.ns))
            continue
        try:
            st = parse_response(data)
        except Exception:               # noqa: BLE001
            st = None
        if st is None:
            continue
        if (last_turn is not None and st.turn < last_turn - 2) or (final is not None and st.run_id != final.run_id):
            close_final()
            out.append(NewCareer(pk.ns))
        if final is not None and st.turn < 78:
            close_final()
        last_turn, cur = st.turn, st
        if st.turn < 78:
            followed.add(st.run_id)
    close_final()
    return out, unfollowed
