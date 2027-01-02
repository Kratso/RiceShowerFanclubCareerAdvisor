"""Wisdom history for a chronological stream of Grand Masters boards."""
from .calendar import year
from .mechanics import MAX_LEVEL
from .state import RunState


class BurstHistory:
    """Keep the level sum and confirmed uses above the cap separate."""

    def __init__(self):
        self.key = None
        self.turn = 0
        self.levels = {}
        self.extra = 0
        self.last_activation = None
        self.entered = None
        self.incomplete = False

    def observe(self, state: RunState) -> None:
        if state.scenario_id != 5 or not state.turn:
            return
        key = (state.run_id, state.start_time)
        t = state.turn
        if key != self.key or t < self.turn:
            self.__init__()
            self.key = key
        levels = state.goddess_levels
        # A reply without the scenario payload cannot establish a new checkpoint.
        if state.bursts_done is None and not any(levels.values()):
            return
        if t > self.turn + 1 and MAX_LEVEL in levels.values():
            self.incomplete = True
        if state.absorbed_this_turn and self.last_activation != t:
            color = state.activated_wisdom
            if color and self.levels.get(color) == MAX_LEVEL:
                self.extra += 1
            elif not color and MAX_LEVEL in levels.values():
                self.incomplete = True
            self.last_activation = t
        state.bursts_done = sum(levels.values()) + self.extra
        state.bursts_lower_bound = self.incomplete
        if t <= 24:
            self.entered = 0
        elif t in (25, 49, 73):
            self.entered = state.bursts_done - int(state.absorbed_this_turn)
        elif not self.turn or year(t) != year(self.turn):
            self.entered = None
        state.year_start_bursts = self.entered
        self.turn, self.levels = t, dict(levels)
