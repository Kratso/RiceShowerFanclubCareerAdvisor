"""The suggestion in plain words: how sure it is, and one reason (the panel's cue and simple view).

`confidence` turns the lead over the runner-up into one of three levels. The limits come from
1,363 recorded turns of strong players, and were then checked on 242 boards rebuilt from Charles's
streams (Stable advisor; share of turns where the player took the first pick):

    lead          recorded     Charles
    under 15      60%          56%      close
    15 to 30      79%          82%      good
    30 or more    91%          90%      clear

That is how often strong players agree, not the chance that the pick is best. Measure it again
(tools/compare.py prints the table) when the scoring changes.
"""
from __future__ import annotations

from .state import RunState

GOOD, CLEAR = 15.0, 30.0        # lead over the runner-up, in scorer points
AGREE = {"close": 60, "good": 80, "clear": 90}
TEXT = {"close": "Close call", "good": "Good pick", "clear": "Clear pick", "only": "Only option"}


def level(lead: float) -> str:
    return "clear" if lead >= CLEAR else "good" if lead >= GOOD else "close"


def confidence(ranked) -> dict | None:
    if not ranked:
        return None
    if len(ranked) == 1:
        return {"level": "only", "text": TEXT["only"], "lead": None, "other": None, "agree": None}
    a, b = ranked[0], ranked[1]
    lead = a.score - b.score
    lv = level(lead)
    return {"level": lv, "text": TEXT[lv], "lead": round(lead, 1), "other": b.label, "agree": AGREE[lv]}


def _best_other(ranked):
    """The best option with another action: what the pick has to beat."""
    return next((r for r in ranked[1:] if r.command.id != ranked[0].command.id), None)


def _driver(ranked) -> str | None:
    """The score part that counts for the pick and sets it apart most from the alternative."""
    top, other = ranked[0], _best_other(ranked)
    mine = {k: v for k, v in top.breakdown.items() if v > 0}
    if not mine:
        return None
    lead = {k: v - max(0, other.breakdown.get(k, 0) if other else 0) for k, v in mine.items()}
    best = max(lead, key=lead.get)
    return best if lead[best] > 0 else max(mine, key=mine.get)


def _train(state: RunState, r, driver: str | None) -> str:
    c = r.command
    rainbows = sum(s.is_friendship for s in c.supports)
    icon = c.fragment
    if driver in ("fragments", "ancestors") and icon:
        n = "two " if icon.count >= 2 else "a "
        lead = "On success, it gives" if c.fail_rate else "It gives"
        return f"{lead} {n}{icon.color.value.title()} shard{'s' if icon.count >= 2 else ''}, which your next Wisdom needs."
    if driver in ("wisdom", "active") and r.absorb is not None:
        return f"Your {r.absorb.value.title()} Wisdom is worth the most on this training."
    if driver in ("classic_pace", "late_wit"):
        return "It helps you catch up on the stats you need by the end of Classic."
    if driver in ("power_gap", "power_recovery"):
        return "Your Power is falling too far behind your Guts."
    if driver == "hints":
        return "A support is offering a useful skill hint here."
    if driver == "bond":
        return "It builds friendship with your supports, for stronger training later."
    if driver == "skill_pts":
        return "It gives more skill points than the other options."
    if driver in ("energy", "lookahead", "low_energy", "recovery", "push"):
        return ("It keeps more energy for the next turns." if c.energy >= 0
                else "It sets up your next turns best.")
    if rainbows:
        return f"{'A support is' if rainbows == 1 else f'{rainbows} supports are'} giving friendship training here, so the gains are big."
    if driver == "stats":
        return "It gives the most useful stats this turn."
    return "It scores best overall this turn."


def reason(state: RunState, ranked) -> str:
    """One sentence on why the first pick is first. "" without options."""
    if not ranked:
        return ""
    r = ranked[0]
    c, driver = r.command, _driver(ranked)
    if c.kind == "race":
        if c.objective:
            return "This race is one of your career goals."
        if r.breakdown.get("objective_goal", 0) > 0:
            return "You need this kind of race to reach your next career goal."
        return "Its rewards beat training this turn."
    if c.kind == "train":
        return _train(state, r, driver)
    if c.kind == "infirmary":
        return "It can cure your bad condition."
    if c.kind == "outing":
        if r.breakdown.get("outings", 0) > 0 or r.breakdown.get("date", 0) > 0:
            return "This outing gives energy and rewards you can't get from training."
        if r.breakdown.get("mood", 0) > 0:
            return "Better mood makes every training stronger."
        return "It restores energy before the next trainings."
    if c.kind == "rest":
        share = state.energy / state.max_energy if state.max_energy else 1
        return ("Your energy is low, so training could fail." if share < 0.5
                else "Resting now sets up better turns ahead.")
    return "It scores best overall this turn."


def wisdom_note(r) -> str:
    """What to do with a ready Wisdom, when that is part of the pick."""
    if r.absorb is not None:
        return f"Use the {r.absorb.value.title()} Wisdom first."
    return "Keep your Wisdom for a later turn." if r.hold else ""


def summary(state: RunState, ranked) -> dict | None:
    if not ranked:
        return None
    return {"reason": reason(state, ranked), "wisdom": wisdom_note(ranked[0]), "confidence": confidence(ranked)}
