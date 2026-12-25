"""Milestone 5: advice on event screens (which choice to pick, and why).

Where the outcomes come from (docs/packet_schema.md, "Events"):

1. **The server's preview.** When an event with choices is on screen the client asks for
   `{event_id}` and gets `data.choice_reward_array`: per `select_index` (= the request's
   `choice_number`, 1 = top option) a `gain_param_array` of `{display_id, effect_value_0..2}`.
   A choice listed twice has two possible outcomes (random success / failure). These are
   exact for this run, and `EventTracker` attaches them to the state on screen.
2. **`data/events.sqlite`** (gm.eventdb): previews harvested from earlier captures
   (`tools/build_event_db.py`) plus hand rows (`hand = 1`) for the Progenitors /
   goddess events. Used when the client didn't ask for a preview (about 2 in 3 picks in the
   recorded runs).
3. Nothing: the choices are listed with "no outcome data".

A random choice's outcomes count equally unless the same database has odds for them: GameTora's
"~NN%" where published, moved by every outcome seen in the captures (gm.eventdb.EventDB.weights).

master.mdb has no per-event outcomes (only `single_mode_event_choice_reward`, the display
types); it gives the names (`text_data` 181 events, 47 skills, 142 conditions).

`display_id` (checked on 47 previews against the stat change after the pick):

| id | meaning | effect_value_0 / _1 |
|---|---|---|
| 1 / 2 | parameter up / down | target (1-5 stats, 10 energy, 11 max energy, 20 mood, 30 SP) / amount |
| 4, 5 | bond | support card id or chara id / amount |
| 6 | skill hint | skill id / hint level |
| 9, 37 | condition gained (37 seen once: Slow Metabolism) | condition id (text_data 142; 1-6, 12, 19-21 are bad) |
| 24 | goddess shard (Change of Pace) | 9040 Red / 9041 Blue / 9042 Yellow |
| 12 | ends the support chain (text_data 394) | |
| 8, 10, 13, 21 | not decoded | shown as "other", valued 0 |
"""
from __future__ import annotations

import copy
import re
from dataclasses import dataclass, field
from pathlib import Path

from .master import GODDESS_COLOR, Master
from .mechanics import Color, FragType
from .state import Command, EventChoice, EventEffect, FragmentIcon, PendingEvent, RunState

from gm.paths import ROOT  # noqa: E402  (GM_HOME in the desktop app)
TABLE_PATH = ROOT / "data" / "events.sqlite"

PARAM_TARGET = {1: "speed", 2: "stamina", 3: "power", 4: "guts", 5: "wit",
                10: "energy", 11: "max_energy", 20: "mood", 30: "sp"}
STATS = ("speed", "stamina", "power", "guts", "wit")
BAD_CONDITIONS = {1, 2, 3, 4, 5, 6, 12, 19, 20, 21}
CHANGE_OF_PACE = 830137003     # Progenitors card: "A Change of Pace with the Goddesses" (the Ancestors colour pick)

DEFAULTS = {
    "max_energy_value": 1.5,    # one point of max energy, x energy price
    "bond_point": 0.9,          # one bond point, x the training bond decay; x ancestors_bond_mult for Progenitors
    "hint_value": 15,           # one hint level (weights.hint)
    "status_good": 20, "status_bad": -40,
    # Practice Perfect ○/◎ alone is only -2% training failure; Pure Passion: Progenitors = pure_passion.value
    "status": {4: -90, 10: 5, 11: 8, 102: 14},   # 4 Slow Metabolism: training gives 0 Speed until healed
    "cures": {10: [6], 11: [6]},   # Practice Perfect removes Practice Poor: worth -status_bad when she has it
    "unknown_gap": 0.0,
}


def _ev_cfg(cfg: dict) -> dict:
    out = dict(DEFAULTS)
    out.update(cfg.get("events") or {})
    out["status"] = {int(k): v for k, v in {**DEFAULTS["status"], **(out.get("status") or {})}.items()}
    out["cures"] = {int(k): [int(x) for x in v] for k, v in {**DEFAULTS["cures"], **(out.get("cures") or {})}.items()}
    return out


def status_value(cid: int, state: RunState, ec: dict) -> float:
    """A condition gained: its own value, plus the bad conditions it heals that she has now.
    Nothing for a good one she already has."""
    if cid in state.conditions and cid not in BAD_CONDITIONS:
        return 0.0
    v = float(ec["status"][cid] if cid in ec["status"] else ec["status_bad"] if cid in BAD_CONDITIONS else ec["status_good"])
    healed = set(ec["cures"].get(cid, ())) & set(state.conditions)
    return v - len(healed) * float(ec["status_bad"])


# ---------------------------------------------------------------- decoding

def decode_gain(g: dict) -> EventEffect:
    d, v0, v1, v2 = (g.get("display_id", 0), g.get("effect_value_0", 0), g.get("effect_value_1", 0),
                     g.get("effect_value_2", 0))
    raw = (d, v0, v1, v2)
    if d in (1, 2) and v0 in PARAM_TARGET:
        t = PARAM_TARGET[v0]
        return EventEffect(t if t not in STATS else "stat", t, v1 if d == 1 else -v1, raw)
    if d in (4, 5):
        return EventEffect("bond", str(v0), v1, raw)
    if d == 6:
        return EventEffect("hint", str(v0), v1, raw)
    if d == 12:
        return EventEffect("drop", raw=raw)
    if d in (9, 37):            # 37: seen once with Slow Metabolism (4) next to Speed -5 / Power +5
        return EventEffect("status", str(v0), 1, raw)
    if d == 24 and v0 in GODDESS_COLOR:
        return EventEffect("shard", GODDESS_COLOR[v0].value, 1, raw)
    return EventEffect("other", f"{d}:{v0}", v1, raw)


def gains(choice: dict) -> list[dict]:
    """The rewards of one `choice_reward_array` entry. The game sends an empty reward as `[]`
    instead of a dict (seen once, 2026-12-07): it says nothing, so it is left out."""
    return [g for g in choice.get("gain_param_array") or () if isinstance(g, dict)]


def choices_from_rewards(arr, n_choices: int = 0, source: str = "preview") -> list[EventChoice]:
    """`choice_reward_array` (or a table entry in the same shape) -> one EventChoice per option."""
    by: dict[int, list[list[EventEffect]]] = {}
    for c in arr or ():
        idx = int(c.get("select_index", 0))
        by.setdefault(idx, []).append([decode_gain(g) for g in gains(c)])
    n = max([n_choices] + list(by))
    return [EventChoice(i, by.get(i, []), source if by.get(i) else "") for i in range(1, n + 1)]


def parse_event(data: dict, master: Master | None = None) -> PendingEvent | None:
    """The event on screen: the first of `unchecked_event_array` (None when there is none)."""
    arr = data.get("unchecked_event_array") or ()
    if not arr:
        return None
    e = arr[0]
    info = e.get("event_contents_info") or {}
    n = len(info.get("choice_array") or ())
    story = int(e.get("story_id") or 0)
    name = (master.story_names.get(story, "") if master else "") or ""
    return PendingEvent(event_id=int(e.get("event_id") or 0), story_id=story, n_choices=n,
                        chara_id=int(e.get("chara_id") or 0),
                        support_card_id=int(info.get("support_card_id") or 0), name=clean(name))


def clean(text: str) -> str:
    """master.mdb text without the replacement chars (emoji the font lacks) and literal '\\n'."""
    text = (text or "").replace("\\n", " ").replace("\n", " ")
    text = re.sub("[�\x00-\x1f]+", "", text)
    return re.sub(r"\s+", " ", text).strip()


# ---------------------------------------------------------------- outcome table

class EventTable:
    """Known events and outcome odds (data/events.sqlite, gm.eventdb): `events` is
    {story_id: {"name", "event_id", "n_choices", "seen", "choices": choice_reward_array, "hand"}}."""

    def __init__(self, path: str | Path | None = TABLE_PATH):
        from .eventdb import EventDB
        self.path = Path(path) if path else None
        self.db = EventDB(self.path)
        self.events: dict[int, dict] = self.db.events

    def lookup(self, story_id: int) -> dict | None:
        return self.events.get(story_id)

    def shared(self, ev: PendingEvent) -> dict | None:
        """A shared event of a character never captured: stories 501xxxNNN are per-character copies of
        event NNN. Another character's copy is used only when 2+ are known, all with the same outcomes,
        and one has this event id (many NNN are different events for each character)."""
        if ev.story_id // 1_000_000 != 501:
            return None
        copies = [e for s, e in self.events.items() if s // 1_000_000 == 501 and s % 1000 == ev.story_id % 1000]
        if len(copies) < 2 or ev.event_id not in {e["event_id"] for e in copies}:
            return None
        first = copies[0]
        same = all((e["n_choices"], e["choices"]) == (first["n_choices"], first["choices"]) for e in copies)
        return first if same and first["n_choices"] == ev.n_choices else None

    def choices(self, ev: PendingEvent) -> list[EventChoice]:
        e = self.lookup(ev.story_id) or self.shared(ev)
        if not e:
            return []
        return choices_from_rewards(e.get("choices"), ev.n_choices, "table")


_table: EventTable | None = None


def default_table() -> EventTable:
    global _table
    if _table is None:
        _table = EventTable()
    return _table


def fill_choices(ev: PendingEvent, preview=None, table: EventTable | None = None) -> PendingEvent:
    """Attach outcomes: the server preview when given, else the table, else unknown."""
    if preview:
        ev.choices = choices_from_rewards(preview, ev.n_choices, "preview")
    else:
        ev.choices = (table or default_table()).choices(ev) or \
            [EventChoice(i) for i in range(1, ev.n_choices + 1)]
    return ev


def deck_chains(st: RunState, master: Master) -> list[dict]:
    rows = []
    for cid in st.deck_cards:
        stories = master.support_chains.get(cid)
        if not stories:
            continue
        name = re.sub(r"^\[[^\]]*\]\s*", "", clean(master.card_names.get(cid, "")))
        step, total = stories.get(st.event.story_id if st.event else None, (0, next(iter(stories.values()))[1]))
        rows.append(dict(card=cid, name=name or str(cid), total=total,
                         step=step, status="now" if step else "waiting", turn=st.turn if step else None))
    return rows


def _chain_result(before: RunState, after: RunState, choice: int | None) -> str:
    from .eventdb import which_outcome
    ev = before.event
    if not ev.is_choice:
        return "active"
    choices = ev.choices or fill_choices(copy.copy(ev)).choices
    flags = []
    for option in choices:
        if choice and option.number != choice:
            continue
        outcomes = option.outcomes
        if choice and len(outcomes) > 1:
            result = which_outcome(option, before, after)
            if result is not None:
                outcomes = [outcomes[result]]
        flags.extend(any(e.kind == "drop" for e in outcome) for outcome in outcomes)
    if flags and all(flags):
        return "dropped"
    return "check" if any(flags) else "active"


class EventTracker:
    """Live glue: a preview response (`choice_reward_array`, nothing else) belongs to the event
    on screen in the last parsed state. `observe` returns that state with exact outcomes."""

    def __init__(self):
        self.last: RunState | None = None
        self.choice = None

    def request(self, data: dict) -> None:
        ev = self.last.event if self.last else None
        if ev and isinstance(data, dict) and data.get("event_id") == ev.event_id and "choice_number" in data:
            self.choice = data["choice_number"]

    def state(self, st: RunState) -> None:
        prev = self.last
        if prev and (prev.run_id, prev.start_time) == (st.run_id, st.start_time) and prev.turn <= st.turn:
            st.inspirations = prev.inspirations | st.inspirations
            old = {r["card"]: r for r in prev.chains}
            for row in st.chains:
                prior = old.get(row["card"])
                if not prior or row["step"] > prior["step"] or row["status"] == "now":
                    continue
                row.update(prior)
                if prior["status"] == "now":
                    row["status"] = ("complete" if row["step"] == row["total"] else
                                     _chain_result(prev, st, self.choice))
        elif st.turn > 1:
            for row in st.chains:
                if not row["step"]:
                    row["status"] = "unknown"
        self.choice = None
        self.last = st

    def preview(self, data: dict) -> RunState | None:
        if not isinstance(data, dict) or "choice_reward_array" not in data or self.last is None:
            return None
        ev = self.last.event
        if ev is None or not ev.is_choice:
            return None
        st = copy.copy(self.last)
        st.event = fill_choices(copy.copy(ev), data["choice_reward_array"])
        st.stat_model = None
        self.last = st
        return st


# ---------------------------------------------------------------- scoring

@dataclass
class ChoiceAdvice:
    number: int
    score: float | None                      # None = no outcome data
    effects: list[str] = field(default_factory=list)   # "Speed +10", "Red shard", ...
    reasons: list[str] = field(default_factory=list)
    breakdown: dict[str, float] = field(default_factory=dict)
    source: str = ""
    variants: int = 1
    drop_probability: float = 0.0


@dataclass
class EventAdvice:
    event: PendingEvent
    ranked: list[ChoiceAdvice]
    summary: str


STAT_LABEL = {"speed": "Speed", "stamina": "Stamina", "power": "Power", "guts": "Guts", "wit": "Wit",
              "sp": "SP", "energy": "Energy", "max_energy": "Max energy", "mood": "Mood"}
POSITION = {1: "top", 2: "2nd", 3: "3rd", 4: "4th", 5: "5th"}


def position(number: int, n: int) -> str:
    if n == 2:
        return "top" if number == 1 else "bottom"
    if number == n and n > 2:
        return "bottom"
    if n == 3 and number == 2:
        return "middle"
    return POSITION.get(number, f"#{number}")


def effect_label(e: EventEffect, master: Master | None) -> str:
    if e.kind == "drop":
        return "Ends chain"
    if e.kind in ("stat", "sp", "energy", "max_energy", "mood"):
        return f"{STAT_LABEL[e.target]} {e.amount:+d}"
    if e.kind == "bond":
        tid = int(e.target)
        name = ""
        if master:
            name = clean(master.card_names.get(tid) or master.chara_names.get(tid) or "")
            name = re.sub(r"^\[[^\]]*\]\s*", "", name)
        return f"bond {e.amount:+d}" + (f" ({name})" if name else "")
    if e.kind == "hint":
        name = clean(master.skill_names.get(int(e.target), "")) if master else ""
        return f"hint {name or 'skill ' + e.target} Lv{e.amount}"
    if e.kind == "status":
        cid = int(e.target)
        name = clean(master.condition_names.get(cid, "")) if master else ""
        return ("bad condition " if cid in BAD_CONDITIONS else "condition ") + (name or f"#{cid}")
    if e.kind == "shard":
        return f"{e.target.capitalize()} shard"
    return f"other ({e.target})"


NPC_BOND = 9000      # bond targets from here up are scenario characters (goddesses, Etsuko, ...), not deck cards


def bond_useless(state: RunState, tid: int) -> bool:
    """Bond with a support card (or its character) that isn't in the deck: it does nothing.
    Random events of other characters' cards hand it out. False when the deck is unknown."""
    if tid >= NPC_BOND and tid < 10000 or not state.deck_cards:
        return False
    if tid >= 10000:
        return tid not in state.deck_cards
    return state.deck_charas is not None and tid not in state.deck_charas


def _bond_full(state: RunState, card_or_chara: int) -> bool:
    for k in (state.deck_cards, state.deck_charas or {}):
        if k.get(card_or_chara, 0) >= 80:
            return True
    for c in state.commands:
        for s in c.supports:
            if s.card_id == card_or_chara and s.bond >= 80:
                return True
    return False


def _bond_target(state: RunState, tid: int) -> tuple[int | None, str, bool]:
    """(bond, card type, Progenitors?) of the deck card an event's bond goes to (by support
    card id or character id); bond None when it can't be told."""
    from .parse import default_master
    m = default_master()
    card = tid if tid in (state.deck_cards or {}) else None
    if card is None and tid < 10000 and m.cards:
        card = next((cid for cid in state.deck_cards or {} if cid in m.cards and m.cards[cid].chara_id == tid), None)
    if card is None:
        return (None, "", tid in (30137, 9040))
    info = m.card(card)
    return (state.deck_cards.get(card, 0), "friend" if info and info.is_friend else (info.card_type if info else ""),
            bool(info and info.is_ancestors))


def effect_value(e: EventEffect, state: RunState, cfg: dict, ctx: dict, ec: dict,
                 master: Master | None = None) -> tuple[str, float]:
    """(breakdown key, value) of one effect, in the scorer's weighted-stat units."""
    from . import evaluate as ev
    from .targets import stat_value
    if e.kind == "stat":
        return "stats", stat_value(state, e.target, e.amount, cfg)
    if e.kind == "sp":
        return "skill_pts", e.amount * ev.sp_weight(state, cfg)
    if e.kind == "energy":
        price = ev.energy_price(state, cfg)
        if e.amount > 0:
            return "energy", min(e.amount, max(state.max_energy - state.energy, 0)) * price
        return "energy", max(e.amount, -state.energy) * price
    if e.kind == "max_energy":
        return "energy", e.amount * ec["max_energy_value"] * ev.energy_price(state, cfg)
    if e.kind == "mood":
        return "mood", ev.mood_change_value(e.amount, state, cfg)
    if e.kind == "bond":
        tid = int(e.target)
        if _bond_full(state, tid) or bond_useless(state, tid):
            return "bond", 0.0
        bond, ctype, anc = _bond_target(state, tid)
        if bond is None:           # deck unknown: the old flat value
            w = ev._sec(cfg, "weights")
            decay = max(0.0, 1.0 - state.turn / w["bond_decay_turn"])
            mult = w["ancestors_bond_mult"] if tid in (30137, 9040) else 1.0
            return "bond", e.amount * ec["bond_point"] * decay * mult
        return "bond", ev.bond_value(bond, e.amount, state, cfg, ctype, anc)
    if e.kind == "hint":
        rel = 1.0
        if e.target.isdigit():
            from .parse import default_master          # lazy: parse imports this module's peers
            tags = (master or default_master()).skill_tags.get(int(e.target))
            rel = ev.skill_relevance(tags, state, cfg) if tags else 1.0
        return "hints", e.amount * ec["hint_value"] * rel
    if e.kind == "status":
        return "status", status_value(int(e.target), state, ec)
    if e.kind == "shard":
        return "fragments", shard_value(Color(e.target), state, cfg, ctx)
    return "other", 0.0


def shard_value(color: Color, state: RunState, cfg: dict, ctx: dict) -> float:
    """One fragment of `color` on the next slot: the scorer's fragment value (type unknown, so
    averaged over the six types). 0 with a full tree, a Wisdom waiting, or a Wisdom absorbed this
    turn (nothing drops until the next turn)."""
    from . import evaluate as ev
    vals = []
    for t in FragType:
        cmd = Command(id="event", kind="event", fragment=FragmentIcon(color, t, 1))
        v, _ = ev.fragment_value(cmd, state, cfg, ctx.get("target"), ctx.get("press", 1.0),
                                 ctx.get("wisdom_v"), ctx.get("cvals"))
        vals.append(v)
    return sum(vals) / len(vals)


def score_choice(ch: EventChoice, state: RunState, cfg: dict, ctx: dict, master: Master | None,
                 odds: tuple[list[float], str] | None = None,
                 chain_cost: tuple[float, float] | None = None) -> ChoiceAdvice:
    """`odds`: (the odds of each outcome, where they come from) from gm.eventdb; None = equally likely."""
    weights, odds_src = odds if odds else (None, "")
    ec = _ev_cfg(cfg)
    if not ch.outcomes:
        return ChoiceAdvice(ch.number, None, [], ["no outcome data for this event"], {}, "")
    n = len(ch.outcomes)
    w = weights if weights and len(weights) == n else [1.0 / n] * n
    totals: list[float] = []
    bd: dict[str, float] = {}
    per = []
    for outcome, wi in zip(ch.outcomes, w):
        t = 0.0
        outcome_labels = []
        for e in outcome:
            k, v = effect_value(e, state, cfg, ctx, ec, master)
            label = effect_label(e, master)
            if e.kind == "hint" and v == 0 and e.amount and ec["hint_value"]:
                label += " (off-goal, +0)"
            outcome_labels.append(label)
            t += v
            bd[k] = bd.get(k, 0.0) + v * wi
        per.append(outcome_labels)
        totals.append(t)
    # Effects common to every outcome first, then "or: ..." per outcome that adds something.
    labels = [lb for lb in per[0] if all(lb in o for o in per[1:])]
    if len(per) > 1:
        labels += ["or: " + ", ".join(x for x in o if x not in labels) for o in per if any(x not in labels for x in o)]
    reasons = []
    for e in ch.outcomes[0]:
        if e.kind == "shard":
            pick = ctx.get("ancestors")
            if pick and pick[0] is not None:
                reasons.append(f"Ancestors pick is {pick[0].value.upper()} ({pick[1]})"
                               if pick[0].value == e.target else f"not the Ancestors pick ({pick[0].value})")
            if state.absorbed_this_turn:
                reasons.append("Wisdom absorbed this turn: the shard is lost")
            elif state.wisdom_ready or len(state.tree) >= 8:
                reasons.append("tree full: the shard is lost")
        if e.kind == "energy" and e.amount > 0 and state.energy + e.amount > state.max_energy:
            reasons.append("energy would overflow")
        if e.kind == "mood" and e.amount > 0 and state.mood >= 5:
            reasons.append("mood already great")
        if e.kind == "bond" and bond_useless(state, int(e.target)):
            reasons.append("bond with a card not in the deck: worth nothing")
        elif e.kind == "bond" and _bond_full(state, int(e.target)):
            reasons.append("bond already 80+")
    if n > 1 and w is weights:
        reasons.append(f"{n} possible outcomes, odds " + " / ".join(f"~{x * 100:.0f}%" for x in w)
                       + (f" ({odds_src})" if odds_src else ""))
    elif n > 1:
        reasons.append(f"{n} possible outcomes (averaged)")
    score = sum(t * wi for t, wi in zip(totals, w))
    risk = sum(wi for outcome, wi in zip(ch.outcomes, w) if any(e.kind == "drop" for e in outcome))
    if risk and chain_cost is not None:
        lost, freed = chain_cost
        bd["chain"] = risk * (freed - lost)
        score += bd["chain"]
        reasons.append(f'Chain {bd["chain"]:+.1f} (lost {risk * lost:.1f}, other chains {risk * freed:+.1f})')
    top = sorted(((k, v) for k, v in bd.items() if k != "chain" and abs(v) >= 0.5), key=lambda kv: -abs(kv[1]))[:3]
    if top:
        reasons.insert(0, ", ".join(f"{k} {v:+.0f}" for k, v in top))
    return ChoiceAdvice(ch.number, round(score, 1), labels, reasons, {k: round(v, 1) for k, v in bd.items()},
                        ch.source, len(ch.outcomes), risk)


def advise_event(state: RunState, cfg: dict, ctx: dict, master: Master | None = None) -> EventAdvice | None:
    ev = state.event
    if ev is None or not ev.is_choice:
        return None
    if not ev.choices:
        fill_choices(ev)
    if not ev.name and master is not None:
        ev.name = clean(master.story_names.get(ev.story_id, ""))
    db = default_table().db
    cost = None
    if any(e.kind == "drop" for c in ev.choices for o in c.outcomes for e in o):
        from .chain_value import drop_cost
        cost = drop_cost(state, cfg, master)
    ranked = [score_choice(c, state, cfg, ctx, master, db.weights(ev.story_id, c), cost) for c in ev.choices]
    from .characters import choice_bonus
    for r in ranked:
        bonus, why = choice_bonus(ev.name, r.number, ev.n_choices, state, cfg, ev.story_id)
        if bonus and r.score is not None:
            r.score = round(r.score + bonus, 1)
            r.breakdown["secret"] = round(bonus, 1)
        r.reasons.extend(why)
    ranked.sort(key=lambda r: (r.score is None, -(r.score or 0.0)))
    best = ranked[0]
    name = ev.name or f"event {ev.event_id}"
    if best.score is None:
        summary = f"{name}: no outcome data ({ev.n_choices} choices). Pick by hand."
    else:
        nxt = next((r for r in ranked[1:] if r.score is not None), None)
        if nxt and best.score - nxt.score < 3:
            gap = f" (near tie with choice {nxt.number}, +{best.score - nxt.score:.1f})"
        else:
            gap = f" (+{best.score - nxt.score:.0f} over choice {nxt.number})" if nxt else ""
        src = "server preview" if best.source == "preview" else "outcome table"
        what = ", ".join(best.effects[:4])
        summary = (f"{name}: pick choice {best.number} ({position(best.number, ev.n_choices)}){gap}"
                   f": {what} [{src}]")
    return EventAdvice(ev, ranked, summary)


def event_dict(adv: EventAdvice) -> dict:
    """JSON for the panel's Suggested card."""
    ev = adv.event
    best = adv.ranked[0] if adv.ranked else None
    return {
        "name": ev.name or f"event {ev.event_id}",
        "event_id": ev.event_id,
        "story_id": ev.story_id,
        "n_choices": ev.n_choices,
        "summary": adv.summary,
        "known": best is not None and best.score is not None,
        "choices": [{"number": r.number, "position": position(r.number, ev.n_choices), "rank": i,
                     "score": r.score, "effects": list(r.effects), "reasons": list(r.reasons),
                     "drop_probability": r.drop_probability,
                     "breakdown": dict(r.breakdown), "source": r.source, "variants": r.variants}
                    for i, r in enumerate(adv.ranked, 1)],
    }
