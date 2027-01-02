"""Shared recovery and Wisdom scoring, with rollback for the original Stable."""
from .state import Color


def enabled(cfg):
    return cfg.get("advisor") == "experimental" or cfg.get("stable_wisdom", False)


def rerank(state, ranked, cfg=None):
    """Apply deltas after lookahead, retaining baseline order on ties."""
    adjust_energy_and_wisdom(state, ranked, cfg)
    if state.turn == 77 and state.goddess_outings_done == 4:
        for r in ranked:
            if r.command.id != "outing:goddess":
                continue
            bonus = r.breakdown.get("outings", 0)
            if bonus > 75:
                r.breakdown["outings"] = 75
                r.score = round(r.score + 75 - bonus, 6)
                r.reasons[:] = [s.replace(" (must go now)", " (completion bonus capped at +75)")
                                for s in r.reasons]
    elif state.turn < 77 and state.energy >= 50 and not any(
            c.enabled and c.objective for c in state.commands):
        for r in ranked:
            if r.absorb == Color.RED or r.command.kind not in ("rest", "outing"):
                continue
            # The base contribution already accounts for overflow and camp timing.
            delta = .5 * r.breakdown.get("energy", 0)
            if delta > 0:
                r.breakdown["recovery"] = round(delta, 6)
                r.score = round(r.score + delta, 6)
                r.reasons.append(f"Energy recovery +{delta:.1f}")
    ranked.sort(key=lambda r: r.score, reverse=True)


def adjust_low_energy(state, ranked, threshold=50):
    """Reprice the usable energy change once. Red already scores a refilled board."""
    if state.turn >= 77 or state.energy >= threshold or any(c.enabled and c.objective for c in state.commands):
        return False
    for r in ranked:
        if r.absorb != Color.RED:
            delta = .25 * r.breakdown.get("energy", 0)
            if delta:
                r.breakdown["low_energy"] = round(delta, 6)
                r.score = round(r.score + delta, 6)
    return True


def adjust_energy_and_wisdom(state, ranked, cfg=None):
    """Apply the original Experimental adjustments without changing tie order."""
    t = state.turn
    if t >= 77:
        return
    goal = any(c.enabled and c.objective for c in state.commands)
    low = adjust_low_energy(state, ranked)
    before = not goal and t + 1 in state.objective_turns
    typical = {Color.BLUE: 58.9, Color.YELLOW: 14.7}
    color = state.wisdom_color
    best = max(ranked, key=lambda r: r.score)
    recovery = low and best.hold and best.command.kind in ("rest", "outing")
    if state.wisdom_ready and color in typical and (goal or before) and not recovery:
        from . import blue
        if color == Color.BLUE and cfg and blue.use_observed_wait(cfg):
            typical[color] = blue.race_wait_value(state, cfg)
        use = t + 1
        while use in state.objective_turns:
            use += 1
        estimate = .5 * typical[color] * .9 ** (use - t)
        if color == Color.YELLOW and (37 <= use <= 40 or 61 <= use <= 64):
            estimate *= 1.15
        blocked = use - t - 1
        for r in ranked:
            if not r.hold:
                continue
            old = r.breakdown.get("wait", 0)
            extra = (blocked - .3) * abs(r.breakdown.get("hold_cost", 0)) if blocked else 0
            credit = min(old, max(0, estimate - extra)) if before else max(old, estimate) - extra
            delta = round((credit if use < 78 else 0) - old, 6)
            if delta:
                r.breakdown["race_wait"] = delta
                r.score = round(r.score + delta, 6)
                r.reasons[:1] = [f"Race schedule adjusts waiting value by {delta:+.1f}"]
