"""Per-trainee tuning: secret events, event chains and the default goal (data/characters.json,
hand-made from GameTora's character pages).

Secret events pay when their conditions are met, mostly race wins on fixed turns; their stats
and SP scale with the deck's Race Bonus. The scorer adds their expected value where a decision
moves it:

* a race on a turn the event needs a win on: p(win)^(wins still needed) x the reward
  (`win_all`), or the expected step up the reward tiers (`win_count`);
* the infirmary while a condition the event wants healed is on (`heal`, Narita Taishin's
  Practice Poor before the Nikkei Sho);
* an event choice that unlocks a secret event (`unlock`) or steers a chain (`chains`).
"""
from __future__ import annotations

import json
from math import comb
from pathlib import Path

from .state import Command, RunState

from gm.paths import ROOT  # noqa: E402  (GM_HOME in the desktop app)
STATS = ("speed", "stamina", "power", "guts", "wit")
_CACHE: dict[str, tuple[float, dict]] = {}


def _cc(cfg: dict) -> dict:
    return {"win_prob": 0.85, "enabled": True, **(cfg.get("characters") or {})}


def table(cfg: dict) -> dict:
    """{card_id: entry} from `characters.file` (default data/characters.json), re-read on change."""
    path = Path(_cc(cfg).get("file") or ROOT / "data" / "characters.json")
    if not path.is_absolute():
        path = ROOT / path
    try:
        mtime = path.stat().st_mtime
    except OSError:
        return {}
    hit = _CACHE.get(str(path))
    if hit and hit[0] == mtime:
        return hit[1]
    try:
        data = json.loads(path.read_text(encoding="utf-8")).get("characters") or {}
    except (OSError, ValueError):
        data = {}
    _CACHE[str(path)] = (mtime, data)
    return data


def entry(state: RunState, cfg: dict) -> dict | None:
    """The trainee's entry: the hand-made card entry (data/characters.json) plus every secret
    event of the character from data/events.sqlite (GameTora, tools/build_secret_events.py).
    A hand-made event wins over the database's one of the same name."""
    if not _cc(cfg)["enabled"] or not state.card_id:
        return None
    hand = table(cfg).get(str(state.card_id))
    from .events import default_table
    found = [se for se in default_table().db.secret.get(state.card_id // 100, ()) if "unvalued" not in se]
    if not found:
        return hand
    e = dict(hand or {})
    names = {x["name"] for x in e.get("secret_events") or ()}
    e["secret_events"] = list(e.get("secret_events") or ()) + [se for se in found if se["name"] not in names]
    return e


def reward_value(rewards: dict, state: RunState, cfg: dict, race_bonus: bool = True) -> float:
    """Value of a reward dict in scorer units; stats and SP x (1 + Race Bonus) when `race_bonus`."""
    from . import evaluate as ev
    from .targets import stat_value
    mult = (ev.race_bonus_mult(state) or 1.0) if race_bonus else 1.0
    v = 0.0
    for s in STATS:
        n = rewards.get(s, 0) + rewards.get("all", 0)
        if n:
            v += stat_value(state, s, n * mult, cfg)
    if rewards.get("sp"):
        v += rewards["sp"] * mult * ev.sp_weight(state, cfg)
    if rewards.get("energy"):
        v += rewards["energy"] * ev.energy_price(state, cfg)
    if rewards.get("mood"):
        v += ev.mood_change_value(rewards["mood"], state, cfg)
    for sid, levels in rewards.get("hints") or ():
        v += ev.skill_hint_value(int(sid), _tags(sid), int(levels), state, cfg)
    for sid, value in rewards.get("skill_value") or ():      # a skill the event unlocks (flat value)
        v += float(value) * ev.skill_relevance(_tags(sid), state, cfg)
    if rewards.get("status") is not None:
        from .events import _ev_cfg, status_value
        v += status_value(int(rewards["status"]), state, _ev_cfg(cfg))
    return v


def _tags(sid):
    from .master import ANY_SKILL
    from .parse import default_master          # lazy: parse imports this module's peers
    return default_master().skill_tags.get(int(sid), ANY_SKILL)


def _won(state: RunState, req: dict) -> bool | None:
    """True = won, False = can't be won any more (raced and lost, or the turn passed), None = to come.
    {"any": [...]}: one of the races is enough."""
    if req.get("any"):
        got = [_won(state, r) for r in req["any"]]
        return True if True in got else (None if None in got else False)
    from .parse import default_master          # lazy: parse imports this module's peers
    base = default_master().program_base
    want = req.get("program")
    for turn, program, rank in state.race_results:
        if turn == req["turn"] and (not want or want in (program, base.get(program))):
            return rank == 1
    return None if state.turn <= req["turn"] else False


def _on_offer(state: RunState, req: dict) -> bool:
    """The race is this turn. `race_condition_array` lists the optional races on offer (an
    objective race isn't in it), so only those are checked against it."""
    if req.get("any"):
        return any(_on_offer(state, r) for r in req["any"])
    if state.turn != req["turn"]:
        return False
    return bool(req.get("objective")) or not state.races_on_offer or req.get("program") in state.races_on_offer


def _possible(e: dict, name: str, state: RunState) -> bool:
    """The trainee's secret event `name` can still happen (no needed race lost or missed)."""
    se = next((x for x in e.get("secret_events") or () if x["name"] == name), None)
    return bool(se) and False not in (_won(state, r) for r in se.get("win_all") or ())


def race_secret_value(cmd: Command, state: RunState, cfg: dict) -> tuple[float, list[str]]:
    """Expected secret-event value of racing now (the race this turn that an event needs won)."""
    e = entry(state, cfg)
    if cmd.kind != "race" or not e:
        return 0.0, []
    p = _cc(cfg)["win_prob"]
    total, why = 0.0, []
    for se in e.get("secret_events") or ():
        if se.get("win_all"):
            status = [_won(state, r) for r in se["win_all"]]
            if False in status:
                continue
            now = [r for r, s in zip(se["win_all"], status) if s is None and _on_offer(state, r)]
            if not now:
                continue
            if se.get("if_missed") and _possible(e, se["if_missed"], state):
                continue                    # a fallback route: only counts once the main one is lost
            left = sum(1 for s in status if s is None)
            v = p ** left * reward_value(se["rewards"], state, cfg)
            if se.get("fallback"):
                v *= 1 - p                  # missing it still leaves the fallback (e.g. win the Arima)
            total += v
            why.append(f"win {now[0]['race']} for secret event “{se['name']}” ({left} win(s) left)")
        elif se.get("win_count"):
            reqs = se["win_count"]
            now = [r for r in reqs if _won(state, r) is None and _on_offer(state, r)]
            if not now:
                continue
            wins = sum(1 for r in reqs if _won(state, r))
            later = sum(1 for r in reqs if r.get("objective") and r["turn"] > state.turn and _won(state, r) is None)
            tiers = sorted(se["tiers"], key=lambda t: t[0])

            def tier(n):
                return max((t for t in tiers if t[0] <= n), key=lambda t: t[0], default=None)

            def expect(base):
                out = 0.0
                for k in range(later + 1):
                    pk = comb(later, k) * p ** k * (1 - p) ** (later - k)
                    t = tier(base + k)
                    out += pk * (reward_value(t[1], state, cfg) if t else 0.0)
                return out
            v = p * (expect(wins + 1) - expect(wins))
            if v > 0:
                total += v
                why.append(f"win {now[0]['race']} for “{se['name']}” ({wins} of {len(reqs)} won so far)")
    return total, why


def infirmary_secret_value(cmd: Command, state: RunState, cfg: dict) -> tuple[float, list[str]]:
    """Healing a condition a secret event wants gone before it fires (Taishin: Practice Poor)."""
    e = entry(state, cfg)
    if cmd.kind != "infirmary" or not e:
        return 0.0, []
    p = _cc(cfg)["win_prob"]
    total, why = 0.0, []
    for se in e.get("secret_events") or ():
        h = se.get("heal")
        if not h or h["condition"] not in state.conditions or state.turn >= h["by_turn"]:
            continue
        status = [_won(state, r) for r in se.get("win_all") or ()]
        if False in status:
            continue
        left = sum(1 for s in status if s is None)
        total += p ** left * reward_value(h["extra"], state, cfg)
        why.append(f"heal {h.get('label', 'the condition')} before “{se['name']}”: bigger reward")
    return total, why


def choice_bonus(event_name: str, number: int, n_choices: int, state: RunState, cfg: dict,
                 story: int = 0) -> tuple[float, list[str]]:
    """Extra value of event choice `number` for this trainee: unlocking a secret event, or
    steering a chain toward its best ending (half the gap at each step: the other step can
    still go either way)."""
    e = entry(state, cfg)
    if not e or not (event_name or story):
        return 0.0, []
    name = (event_name or "").strip().lower()
    p = _cc(cfg)["win_prob"]
    total, why = 0.0, []
    for se in e.get("secret_events") or ():
        u = se.get("unlock")
        hit = u and ((story and u.get("story") == story) or (u.get("event") or "").lower() == name)
        if hit and u["choice"] == number:
            total += p * reward_value(se["rewards"], state, cfg)
            why.append(f"unlocks secret event “{se['name']}”" + (f" ({se['note']})" if se.get("note") else ""))
    for ch in e.get("chains") or ():
        if name not in (x.lower() for x in ch["events"]):
            continue
        vals = {k: reward_value(r, state, cfg, race_bonus=False) for k, r in ch["outcomes"].items()}
        other = vals.get("other", 0.0)
        mine = vals.get(str(number))
        if mine is None:
            continue
        best = max(vals, key=vals.get)
        total += (mine - other) / 2
        if best == str(number):
            why.append(f"{ch['name']}: pick {number} at both steps for the best ending")
    return total, why


def default_goal(state: RunState, cfg: dict) -> dict | None:
    """The trainee's default goal pick (event / style / variant) from data/characters.json."""
    e = entry(state, cfg)
    return dict(e["goal"]) if e and e.get("goal") else None
