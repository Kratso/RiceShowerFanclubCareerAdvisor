"""The Progenitors goddess outings ("dates", command 390) and what each one gives
(data/goddess_dates.json, from GameTora).

Dates 1-3 are one with each goddess (Darley Arabian, Godolphin Barb, Byerley Turk), in any
order and each once; date 4 ("From Goddesses to Students", three choices) comes after all
three, and date 5 ("From Students to You") after date 4. The scorer values the goddess outing
as the best date on offer now, and the panel names the goddess to pick.

Energy and mood are left to the scorer's own energy (overflow included) and mood pricing.
"""
from __future__ import annotations

import json
from pathlib import Path

from .state import RunState

from gm.paths import ROOT  # noqa: E402  (GM_HOME in the desktop app)
GODDESSES = ("darley", "godolphin", "byerley")
CHAIN = GODDESSES + ("students", "you")
_CACHE: dict[str, tuple[float, dict]] = {}


def table() -> dict:
    path = ROOT / "data" / "goddess_dates.json"
    try:
        mtime = path.stat().st_mtime
    except OSError:
        return {}
    hit = _CACHE.get(str(path))
    if hit and hit[0] == mtime:
        return hit[1]
    try:
        data = json.loads(path.read_text(encoding="utf-8")).get("dates") or {}
    except (OSError, ValueError):
        data = {}
    _CACHE[str(path)] = (mtime, data)
    return data


def on_offer(state: RunState) -> list[str]:
    """Dates the next goddess outing can be: any goddess not dated yet, else date 4, else 5."""
    done = state.goddess_dates_done
    if done is None:
        return []
    left = [g for g in GODDESSES if g not in done]
    if left:
        return left
    return next(([k] for k in ("students", "you") if k not in done), [])


def _rewards(key: str, state: RunState, cfg: dict) -> list[dict]:
    d = table().get(key) or {}
    return d.get("choices") or ([d["rewards"]] if d.get("rewards") else [])


def share(cfg: dict) -> float:
    """Share of a date's stats / SP / hints / status that counts on the turn it is taken. The
    chain gets finished either way (goddess_outings), so most of it comes whenever the date is
    taken; what decides the turn is energy, mood, the heal and the max energy, and which date
    is best now."""
    return float((cfg.get("goddess_dates") or {}).get("reward_share", 0.2))


def reward_value(r: dict, state: RunState, cfg: dict) -> float:
    """Value of one date's rewards on the turn it is taken, energy and mood left out (the
    scorer prices those): stats / SP / hints / status x `share`, the heal and max energy in full."""
    from . import characters as ch
    from . import evaluate as ev
    from .events import BAD_CONDITIONS
    rest = {k: v for k, v in r.items() if k not in ("energy", "mood", "max_energy", "heal", "status")}
    v = ch.reward_value(rest, state, cfg, race_bonus=False) * share(cfg)
    if r.get("status") is not None:     # a condition starts on the turn of the date: counted in full
        v += ch.reward_value({"status": r["status"]}, state, cfg, race_bonus=False)
    if r.get("max_energy"):
        v += r["max_energy"] * (cfg.get("events") or {}).get("max_energy_value", 1.5) * ev.energy_price(state, cfg)
    if r.get("heal"):
        bad = len(set(state.conditions) & BAD_CONDITIONS)
        v += bad * -float((cfg.get("events") or {}).get("status_bad", -40))
    return v


def best_date(state: RunState, cfg: dict) -> tuple[str, float, dict] | None:
    """(date key, value without energy / mood, the rewards counted) of the best date on offer."""
    from . import evaluate as ev
    best, best_key = None, None
    room = max(state.max_energy - state.energy, 0)
    for key in on_offer(state):
        for r in _rewards(key, state, cfg):
            v = reward_value(r, state, cfg)
            k = v + min(r.get("energy", 0), room) * ev.energy_price(state, cfg)   # the energy it brings now
            if best_key is None or k > best_key:
                best, best_key = (key, v, r), k
    return best


def label(key: str) -> str:
    d = table().get(key) or {}
    who = {"darley": "Darley Arabian", "godolphin": "Godolphin Barb", "byerley": "Byerley Turk"}.get(key)
    n = CHAIN.index(key) + 1 if key in CHAIN else "?"
    return f"date {n if key not in GODDESSES else '1-3'}: {d.get('name', key)}" + (f" ({who})" if who else "")
