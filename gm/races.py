"""Which turns the run has raced (consecutive-race penalty) and how each race went (secret
events that need wins, gm.characters).

Racing on three or more turns in a row risks an after-race penalty (mood down, stats down,
sometimes a bad condition). No single packet says how many races came before: `race_history`
is only sent on some responses, so the log also records every response that starts a race
(`race_start_info`) and the run's year-end races (venus_race_history_array). One log per
process, fed every packet in order; a turn that jumps back starts a new run.
"""
from __future__ import annotations

from .calendar import GM_TURN
from .state import RunState

# The final phase (after the GM race on turn 78): SP the ending events still give, by the event
# waiting for its choice. Measured on 15 captured careers (2026-12): 196-247 SP in all, the same
# per event in every one. The ending chain is 205025, 10 or 2, 205026, 24, (7,) 6.
ENDING_SP_LEFT = {205025: 232, 10: 101, 2: 104, 205026: 91, 24: 31, 7: 20, 6: 20}
ENDING_SP_ALL = ENDING_SP_LEFT[205025]
# ...and each stat they still raise (below 1200; half past it, up to the cap): 61-71 in all.
ENDING_STATS_LEFT = {205025: 69, 10: 36, 2: 39, 205026: 36, 24: 16, 7: 5, 6: 5}
ENDING_STATS_ALL = ENDING_STATS_LEFT[205025]


class RaceLog:
    def __init__(self) -> None:
        self.turns: set[int] = set()
        self.results: dict[tuple[int, int], int] = {}   # (turn, program id) -> finish, from race_history
        self.won = False                                # any race won this run (maiden races closed)
        self.last_turn: int | None = None
        self.final = False                              # the GM race's result was seen (gm.state.final_phase)
        self.ending_seen = False                        # an ending event has come up since
        self.pending: int = 0                           # the event waiting for a choice on the last packet

    def complete_independent_training(self) -> None:
        # Two successive independent careers can both first appear at turn 78.
        self.turns.clear()
        self.results.clear()
        self.won = False
        self.last_turn = None
        self.final = self.ending_seen = True

    def feed(self, resp) -> None:
        data = resp.get("data", resp) if isinstance(resp, dict) else None
        if not isinstance(data, dict):
            return
        chara = data.get("chara_info")
        turn = chara.get("turn") if isinstance(chara, dict) else None
        if isinstance(turn, int):
            if self.last_turn is not None and turn < self.last_turn - 2:
                self.turns, self.results, self.won = set(), {}, False    # a new run
                self.final, self.ending_seen = False, False
            self.last_turn = turn
            ue = data.get("unchecked_event_array") or ()
            self.pending = int(ue[0].get("event_id") or 0) if ue and isinstance(ue[0], dict) else 0
            if self.final and self.pending in ENDING_SP_LEFT:
                self.ending_seen = True
            if data.get("race_start_info"):
                self.turns.add(turn)
        for r in data.get("race_history") or ():
            if isinstance(r, dict) and isinstance(r.get("turn"), int):
                self.turns.add(r["turn"])
                self.results[(r["turn"], r.get("program_id"))] = r.get("result_rank")
                self.won = self.won or r.get("result_rank") == 1
        venus = data.get("venus_data_set")
        if isinstance(turn, int):                       # career packets only (they all carry chara_info)
            for rr in (data.get("race_reward_info"), venus.get("race_reward_info") if isinstance(venus, dict) else None):
                if isinstance(rr, dict) and rr.get("result_rank") == 1:
                    self.won = True                     # the race-end screen, before race_history shows it
                if rr and turn >= GM_TURN:
                    self.final = True                   # the GM race is run: the final phase starts
        if isinstance(venus, dict):
            for r in venus.get("venus_race_history_array") or ():
                if isinstance(r, dict) and isinstance(r.get("turn"), int):
                    self.turns.add(r["turn"])

    def apply(self, state: RunState) -> RunState:
        state.final_phase = self.final and state.turn >= GM_TURN
        if state.final_phase:
            state.ending_sp_left = ENDING_SP_LEFT.get(self.pending, 0) if self.ending_seen else ENDING_SP_ALL
            state.ending_stats_left = ENDING_STATS_LEFT.get(self.pending, 0) if self.ending_seen else ENDING_STATS_ALL
        state.race_turns = sorted(t for t in self.turns if t < state.turn) or state.race_turns
        known = {(t, p): r for t, p, r in state.race_results}
        known.update({k: r for k, r in self.results.items() if k[0] < state.turn})
        state.race_results = sorted((t, p, r) for (t, p), r in known.items())
        if self.won and state.races_on_offer:
            # race_condition_array keeps listing maiden races after a win, and most packets
            # carry no race_history to tell: only a trainee without a win can enter them.
            from .parse import MAIDEN_GRADE, default_master
            m = default_master()
            state.races_on_offer = frozenset(pid for pid in state.races_on_offer
                                             if (m.career_program(pid) or (0, 0, 0, 0))[3] != MAIDEN_GRADE)
        return state
