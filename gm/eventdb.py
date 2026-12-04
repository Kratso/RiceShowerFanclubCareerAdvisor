"""data/events.sqlite: known events, the odds of random outcomes, and the outcomes seen.

Written by tools/build_event_db.py; read here (read-only) by the advisor.

Tables
------
events    story -> name, event_id, n_choices, seen, hand, choices (the server's
          choice_reward_array as JSON). Harvested from captured previews; `hand` rows are
          maintained by hand and never overwritten. Used when the client didn't ask for a
          preview (gm.events.EventTable).
odds      the published odds of a random choice's outcomes (GameTora's "~NN%"), one row
          per outcome: story (or -N = every 501xxxNNN story, the per-character copies of a
          shared event), choice, outcome, pct, effects (JSON list of `effect_key`).
observed  one row per random pick seen in the captures: which outcome happened, told
          apart by the stat / energy / mood / SP / condition change after the pick
          (`which_outcome`). Keyed by (run_id, ns) so a rebuild never counts one twice.

The odds the advisor uses (`weights`) start from the published odds, or equal odds when
there are none, worth PRIOR_WEIGHT picks, and move with every outcome seen.
"""
from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from pathlib import Path

from .state import EventChoice, EventEffect, RunState

from gm.paths import ROOT  # noqa: E402  (GM_HOME in the desktop app)
DB_PATH = ROOT / "data" / "events.sqlite"
PRIOR_WEIGHT = 10.0       # the published (or equal) odds count as this many picks

SCHEMA = """
create table if not exists events (
    story     integer primary key,
    name      text    not null default '',
    event_id  integer not null default 0,
    n_choices integer not null,
    seen      integer not null default 0,
    hand      integer not null default 0,
    choices   text    not null              -- choice_reward_array (JSON)
);
create table if not exists odds (
    story    integer not null,               -- story_id, or -N for every 501xxxNNN story
    name     text    not null,
    choice   integer not null,               -- choice_number (1 = top option)
    outcome  integer not null,               -- 1, 2, ... in the source's order
    pct      real    not null,
    effects  text    not null,               -- JSON list of effect_key
    source   text    not null,
    primary key (story, choice, outcome)
);
create table if not exists observed (
    run_id   text    not null,               -- hash of the career id
    ns       integer not null,               -- capture timestamp of the pick
    story    integer not null,
    choice   integer not null,
    effects  text    not null,               -- JSON sorted list of effect_key of the outcome that happened
    n        integer not null,               -- outcomes the choice had
    primary key (run_id, ns)
);
"""


def effect_key(e: EventEffect) -> str:
    """kind:target:sign for numbers, kind:target for conditions and undecoded effects."""
    if e.kind in ("status", "other", "hint", "shard", "bond"):
        return f"{e.kind}:{e.target}"
    return f"{e.kind}:{e.target}:{'+' if e.amount > 0 else '-'}"


def outcome_key(outcome: list[EventEffect]) -> frozenset[str]:
    return frozenset(effect_key(e) for e in outcome)


def _jaccard(a: frozenset, b: frozenset) -> float:
    return len(a & b) / len(a | b) if a | b else 0.0


def connect(path: str | Path = DB_PATH, write: bool = False) -> sqlite3.Connection:
    if write:
        db = sqlite3.connect(path)
        db.executescript(SCHEMA)
        return db
    return sqlite3.connect(f"file:{Path(path).as_posix()}?mode=ro", uri=True)


class EventDB:
    def __init__(self, path: str | Path | None = DB_PATH):
        self.events: dict[int, dict] = {}
        # (story, choice) -> [(pct, effect keys)] in the source's order
        self.odds: dict[tuple[int, int], list[tuple[float, frozenset[str]]]] = {}
        self.odds_source: dict[tuple[int, int], str] = {}
        # (story, choice) -> {outcome effect keys: times seen}
        self.seen: dict[tuple[int, int], dict[frozenset[str], int]] = {}
        if path is None or not Path(path).exists():
            return
        with closing(connect(path)) as db:
            for story, name, eid, n, seen, hand, choices in db.execute(
                    "select story, name, event_id, n_choices, seen, hand, choices from events"):
                e = {"name": name, "event_id": eid, "n_choices": n, "seen": seen, "choices": json.loads(choices)}
                if hand:
                    e["hand"] = True
                self.events[story] = e
            for story, choice, pct, eff, src in db.execute(
                    "select story, choice, pct, effects, source from odds order by story, choice, outcome"):
                self.odds.setdefault((story, choice), []).append((float(pct), frozenset(json.loads(eff))))
                self.odds_source[(story, choice)] = src
            for story, choice, eff, cnt in db.execute(
                    "select story, choice, effects, count(*) from observed group by story, choice, effects"):
                self.seen.setdefault((story, choice), {})[frozenset(json.loads(eff))] = cnt

    def _get(self, table: dict, story_id: int, choice: int):
        hit = table.get((story_id, choice))
        if hit is None and story_id // 1_000_000 == 501:
            hit = table.get((-(story_id % 1000), choice))
        return hit

    def prior(self, story_id: int, ch: EventChoice) -> list[float] | None:
        """The published odds, matched to `ch`'s outcomes by their effects (None = none fit)."""
        rows = self._get(self.odds, story_id, ch.number)
        if not rows or len(rows) != len(ch.outcomes):
            return None
        free = list(range(len(rows)))
        out: list[float] = []
        for k in (outcome_key(o) for o in ch.outcomes):
            j = max(free, key=lambda j: _jaccard(k, rows[j][1]))
            if _jaccard(k, rows[j][1]) == 0.0:
                return None
            free.remove(j)
            out.append(rows[j][0])
        total = sum(out)
        return [w / total for w in out] if total > 0 else None

    def counts(self, story_id: int, ch: EventChoice) -> list[int]:
        """Times each of `ch`'s outcomes was seen (by exact effect keys; the story's own picks only)."""
        seen = self.seen.get((story_id, ch.number), {})
        return [seen.get(outcome_key(o), 0) for o in ch.outcomes]

    def weights(self, story_id: int, ch: EventChoice) -> tuple[list[float], str] | None:
        """(one weight per outcome, a note on where they come from), or None for equal odds
        with nothing to go on."""
        n = len(ch.outcomes)
        if n < 2:
            return None
        prior = self.prior(story_id, ch)
        cnt = self.counts(story_id, ch)
        seen = sum(cnt)
        if prior is None and not seen:
            return None
        base = prior or [1.0 / n] * n
        w = [(PRIOR_WEIGHT * b + c) / (PRIOR_WEIGHT + seen) for b, c in zip(base, cnt)]
        src = []
        if prior is not None:
            src.append((self._get(self.odds_source, story_id, ch.number) or "published").split(",")[0])
        if seen:
            src.append(f"{seen} seen")
        return w, " + ".join(src)


# ---------------------------------------------------------------- which outcome happened

def _clamp(x: int, lo: int, hi: int) -> int:
    return max(lo, min(hi, x))


def which_outcome(ch: EventChoice, before: RunState, after: RunState) -> int | None:
    """Index of the outcome of `ch` that matches the change from `before` to `after`, or
    None when no outcome clearly fits (two fit equally, or none fits within a few points)."""
    if len(ch.outcomes) < 2:
        return None
    errs = []
    for o in ch.outcomes:
        energy, mood, sp = before.energy, before.mood, before.skill_pts
        max_e = before.max_energy
        stats = dict(before.stats)
        gained: set[int] = set()
        for e in o:
            if e.kind == "max_energy":
                max_e += e.amount
            elif e.kind == "energy":
                energy += e.amount
            elif e.kind == "mood":
                mood += e.amount
            elif e.kind == "sp":
                sp += e.amount
            elif e.kind == "stat" and e.target in stats:
                stats[e.target] += e.amount
            elif e.kind == "status":
                gained.add(int(e.target))
        err = abs(_clamp(energy, 0, max_e) - after.energy) + 10 * abs(_clamp(mood, 1, 5) - after.mood)
        err += abs(sp - after.skill_pts) + sum(abs(stats[s] - after.stats.get(s, stats[s])) for s in stats)
        new = set(after.conditions) - set(before.conditions)
        err += 20 * len(gained ^ new)
        errs.append(err)
    best = min(range(len(errs)), key=errs.__getitem__)
    rest = [e for i, e in enumerate(errs) if i != best]
    if errs[best] > 10 or min(rest) - errs[best] < 5:
        return None
    return best
