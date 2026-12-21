"""Estimate how much each entry improves the chance of meeting a career deadline."""
from functools import lru_cache

from . import calendar as cal
from .master import Master
from .state import RunState

# Representative GM programs. All course variants pay the same base fans.
YEAR_END_PROGRAMS = {cal.GROWTH_RACE_TURN: 2601, cal.WBC_TURN: 2701, cal.SWBC_TURN: 2801}


def goal_chances(state: RunState, master: Master, calendar: dict, programs, goal: dict,
                 needed: int, settings: dict, fallback: int) -> dict[int, float]:
    """Compare entering each race now with waiting. Future turns allow at most one
    career entry, followed by any automatic race. A successful entry earns its
    first-place fans and, where applicable, one result. A miss earns neither.
    """
    results = goal["kind"] == "results"
    won = any(rank == 1 for _, _, rank in state.race_results)

    def option(pid, turn):
        info = master.career_program(pid)
        grade = info[3] if info else 0
        counts = results and turn > goal["since"] and 0 < grade <= goal["grade"]
        gain = state.projected_fans(master.winning_fans(pid, fallback))
        return master.required_fans(pid), gain, int(counts), grade == 800

    slots = []
    for turn in range(state.turn, goal["turn"] + 1):
        if turn > state.turn:
            if turn in state.objective_turns:
                pid = state.objective_programs.get(turn)
                entries = [option(pid, turn)] if pid else []
            elif not calendar and not results and cal.race_available(turn):
                entries = [(0, state.projected_fans(fallback), 0, False)]
            else:
                entries = [option(pid, turn) for pid in calendar.get(turn, ())]
            if entries:
                slots.append(entries)
        if turn in YEAR_END_PROGRAMS:
            gain = state.projected_fans(master.winning_fans(YEAR_END_PROGRAMS[turn]))
            slots.append([(0, gain, 0, False)])

    # Above the highest gate extra fans cannot change a results plan.
    cap = (max((gate for races in slots for gate, *_ in races), default=0)
           if results else goal["fans"])

    def improve(index, fans, remaining, gain, counts, wait):
        p = settings["place_prob" if counts else "fans_prob"]
        success = chance(index, min(cap, fans + gain), remaining - counts, True)
        return p * (success - wait)

    @lru_cache(maxsize=None)
    def chance(index, fans, remaining, has_win):
        if (results and remaining <= 0) or (not results and fans >= cap):
            return 1.0
        if index == len(slots):
            return 0.0
        wait = chance(index + 1, fans, remaining, has_win)
        # For the same result and success probability, more fans always dominate.
        best = {}
        for gate, gain, counts, maiden in slots[index]:
            if gate <= fans and not (maiden and has_win):
                best[counts] = max(best.get(counts, 0), gain)
        delta = max((improve(index + 1, fans, remaining, gain, counts, wait)
                     for counts, gain in best.items()), default=0.0)
        return wait + max(0.0, delta)

    fans = min(state.fans, cap)
    wait = chance(0, fans, needed, won)
    values = {}
    for pid in programs:
        gate, gain, counts, _ = option(pid, state.turn)
        if gate <= state.fans:
            values[pid] = improve(0, fans, needed, gain, counts, wait)
    chance.cache_clear()
    return values
