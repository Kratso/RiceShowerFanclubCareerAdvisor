"""Expected change in future deck rewards if a support chain ends now."""
import json
from functools import lru_cache
from math import comb

from .calendar import SUMMER_TURNS, SWBC_TURN
from .paths import ROOT


@lru_cache(maxsize=1)
def _rewards():
    try:
        return json.loads((ROOT / "data/chain_rewards.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _step_value(story, final, state, cfg, master, skills):
    from .evaluate import energy_price, skill_relevance, sp_weight
    from .targets import stat_value
    row = _rewards().get(str(story))
    if not row:
        return 30.0 if final else 15.0
    value = row.get("skill_point", 0) * sp_weight(state, cfg)
    energy = min(state.max_energy - state.energy, max(-state.energy, row.get("vital", 0)))
    value += energy * energy_price(state, cfg)
    for key, amount in row.items():
        if key in ("speed", "stamina", "power", "guts", "wiz"):
            value += stat_value(state, "wit" if key == "wiz" else key, amount, cfg)
        elif "/" in key:
            group = tuple(map(int, key.split("/")))
            sid = skills.get(group)
            if sid in state.learned_skills:
                continue
            levels = min(amount, max(0, 5 - state.skill_tips.get(group, 0)))
            tags = master.skill_tags.get(sid)
            relevance = skill_relevance(tags, state, cfg) if tags else 1.0
            value += levels * (cfg.get("events") or {}).get("hint_value", 15) * relevance
    return value


def opportunity_cost(chains, turns, rate):
    """Return (own rewards lost, extra rewards for others) on dropping chains[0].

    Binomial count of future opportunities. Each opportunity advances one uniformly
    chosen unfinished card. Merge paths reaching the same remaining step counts.
    """
    slots = min(turns, sum(map(len, chains)))
    # Probability that at least i + 1 events fit.
    tail = []
    p = 1.0
    for i in range(slots):
        p -= comb(turns, i) * rate**i * (1 - rate)**(turns-i)
        tail.append(max(0.0, p))

    def forecast(remaining):
        paths = {remaining: 1.0}
        own = others = 0.0
        for chance in tail:
            following = {}
            for counts, prob in paths.items():
                active = sum(n > 0 for n in counts)
                for i, n in enumerate(counts):
                    if not n:
                        continue
                    weight = prob / active
                    reward = weight * chance * chains[i][-n]
                    if i == 0:
                        own += reward
                    else:
                        others += reward
                    key = counts[:i] + (n-1,) + counts[i+1:]
                    following[key] = following.get(key, 0.0) + weight
            paths = following
        return own, others

    lengths = tuple(map(len, chains))
    own, other = forecast(lengths)
    _, freed = forecast((0,) + lengths[1:])
    return own, freed - other


def drop_cost(state, cfg, master):
    current = next((r for r in state.chains if r["status"] == "now"), None)
    if not current or current["step"] >= current["total"] or master is None:
        return None
    turns = sum(t not in SUMMER_TURNS for t in range(state.turn + 1, SWBC_TURN))
    rate = (cfg.get("events") or {}).get("chain_rate", 0.21)
    skills = {}
    for sid, group in sorted(master.skill_group.items()):
        skills.setdefault(group, sid)
    chains = []
    for r in [current] + [r for r in state.chains if r["status"] in ("waiting", "active", "check")]:
        stories = {step: story for story, (step, _) in master.support_chains.get(r["card"], {}).items()}
        chains.append([_step_value(stories.get(i), i == r["total"], state, cfg, master, skills)
                       for i in range(r["step"] + 1, r["total"] + 1)])
    return opportunity_cost(chains, turns, max(0.0, min(1.0, rate)))
