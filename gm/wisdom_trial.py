"""Experimental ranking adjustments for low energy and Wisdom timing around races."""
from .state import Color


def rerank(state, ranked):
    """Apply deltas after lookahead, retaining baseline order on ties."""
    t = state.turn
    if t >= 77:
        return
    goal = any(c.enabled and c.objective for c in state.commands)
    low = not goal and state.energy < 50
    if low:
        for r in ranked:
            if r.absorb != Color.RED:
                delta = .25 * r.breakdown.get("energy", 0)
                if delta:
                    r.breakdown["low_energy"] = round(delta, 6)
                    r.score = round(r.score + delta, 6)
    before = not goal and t + 1 in state.objective_turns
    typical = {Color.BLUE: 58.9, Color.YELLOW: 14.7}
    color = state.wisdom_color
    best = max(ranked, key=lambda r: r.score)
    recovery = low and best.hold and best.command.kind in ("rest", "outing")
    if state.wisdom_ready and color in typical and (goal or before) and not recovery:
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
    ranked.sort(key=lambda r: r.score, reverse=True)
