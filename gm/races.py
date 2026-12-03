"""Which turns the run has raced (consecutive-race penalty) and how each race went (secret
events that need wins, gm.characters).

Racing on three or more turns in a row risks an after-race penalty (mood down, stats down,
sometimes a bad condition). No single packet says how many races came before: `race_history`
is only sent on some responses, so the log also records every response that starts a race
(`race_start_info`) and the run's year-end races (venus_race_history_array). One log per
process, fed every packet in order; a turn that jumps back starts a new run.
"""
from __future__ import annotations

from .state import RunState


class RaceLog:
    def __init__(self) -> None:
        self.turns: set[int] = set()
        self.results: dict[tuple[int, int], int] = {}   # (turn, program id) -> finish, from race_history
        self.last_turn: int | None = None

    def feed(self, resp) -> None:
        data = resp.get("data", resp) if isinstance(resp, dict) else None
        if not isinstance(data, dict):
            return
        chara = data.get("chara_info")
        turn = chara.get("turn") if isinstance(chara, dict) else None
        if isinstance(turn, int):
            if self.last_turn is not None and turn < self.last_turn - 2:
                self.turns, self.results = set(), {}    # a new run
            self.last_turn = turn
            if data.get("race_start_info"):
                self.turns.add(turn)
        for r in data.get("race_history") or ():
            if isinstance(r, dict) and isinstance(r.get("turn"), int):
                self.turns.add(r["turn"])
                self.results[(r["turn"], r.get("program_id"))] = r.get("result_rank")
        venus = data.get("venus_data_set")
        if isinstance(venus, dict):
            for r in venus.get("venus_race_history_array") or ():
                if isinstance(r, dict) and isinstance(r.get("turn"), int):
                    self.turns.add(r["turn"])

    def apply(self, state: RunState) -> RunState:
        state.race_turns = sorted(t for t in self.turns if t < state.turn) or state.race_turns
        known = {(t, p): r for t, p, r in state.race_results}
        known.update({k: r for k, r in self.results.items() if k[0] < state.turn})
        state.race_results = sorted((t, p, r) for (t, p), r in known.items())
        return state
