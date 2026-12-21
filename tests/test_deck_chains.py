import unittest

from gm.chain_value import opportunity_cost
from gm.events import EventTracker, advise_event, deck_chains, effect_label, event_dict, score_choice
from gm.master import no_master
from gm.state import PendingEvent, RunState


class DeckChains(unittest.TestCase):
    def setUp(self):
        self.master = no_master()
        self.master.card_names = {10: "[Title] Support"}
        self.master.support_chains = {10: {101: (1, 2), 102: (2, 2)}, 20: {201: (1, 2), 202: (2, 2)}}
        self.tracker = EventTracker()

    def feed(self, turn, story=None, run="one", sp=0):
        st = RunState(turn=turn, stats={}, energy=30, run_id=run, deck_cards={10: 0, 30: 0}, skill_pts=sp)
        if story:
            st.event = PendingEvent(42, story, 2)
        st.chains = deck_chains(st, self.master)
        self.tracker.state(st)
        self.assertEqual(len(st.chains), 1)
        return st.chains[0]

    def preview(self, mixed=False):
        rewards = [{"select_index": 1, "gain_param_array": []},
                   {"select_index": 2, "gain_param_array": [{"display_id": 12}]}]
        if mixed:
            rewards.append({"select_index": 2, "gain_param_array": [
                {"display_id": 1, "effect_value_0": 30, "effect_value_1": 20}]})
        st = self.tracker.preview({"choice_reward_array": rewards})
        self.assertEqual(effect_label(st.event.choices[1].outcomes[0][0], None), "Ends chain")

    def test_deck_only_and_completion(self):
        self.assertEqual(self.feed(1, 201)["status"], "waiting")
        self.assertEqual(self.feed(3, 101)["name"], "Support")
        self.assertEqual(self.feed(3, 101)["step"], 1)
        self.assertEqual(self.feed(4, 102)["status"], "now")
        self.assertEqual(self.feed(4)["status"], "complete")
        self.assertEqual(self.feed(6, run="two")["status"], "unknown")

    def test_drop_persists_until_new_run(self):
        row = self.feed(1, 101)
        self.preview()
        self.tracker.request({"event_id": 42, "choice_number": 2})
        self.assertEqual(self.feed(1)["status"], "dropped")
        self.assertEqual(row["status"], "now")
        self.assertEqual(self.feed(35)["status"], "dropped")
        self.assertEqual(self.feed(1, run="two")["status"], "waiting")

    def test_uncertain_drop_and_later_evidence(self):
        self.feed(1, 101)
        self.preview()
        self.tracker.request({"event_id": 43, "choice_number": 2})
        self.assertEqual(self.feed(2)["status"], "check")
        self.assertEqual(self.feed(3, 102)["status"], "now")

    def test_random_outcome(self):
        for sp, expected in [(0, "dropped"), (10, "check"), (20, "active")]:
            self.feed(1, 101)
            self.preview(mixed=True)
            self.tracker.request({"event_id": 42, "choice_number": 2})
            self.assertEqual(self.feed(1, sp=sp)["status"], expected)

    def test_risk_changes_ranking_and_is_serialized(self):
        self.feed(70, 101)
        self.preview(mixed=True)
        st = self.tracker.last
        # A single guaranteed opportunity. The unobserved finale uses the 30 point estimate.
        cfg = {"events": {"chain_rate": 1}}
        result = event_dict(advise_event(st, cfg, {}, self.master))
        safe, risky = result["choices"]
        self.assertEqual(safe["number"], 1)
        self.assertEqual(risky["drop_probability"], 0.5)
        self.assertEqual(risky["breakdown"]["chain"], -15)
        st.turn = 71
        self.assertEqual(advise_event(st, cfg, {}, self.master).ranked[0].number, 2)

    def test_weak_chain_can_be_worth_dropping(self):
        self.feed(70, 101)
        self.preview(mixed=True)
        st = self.tracker.last
        cost = opportunity_cost([[4], [40]], 1, 1)
        self.assertEqual(cost, (2, 20))
        choice = st.event.choices[1]
        result = score_choice(choice, st, {}, {}, None, ([0.25, 0.75], "test"), cost)
        self.assertEqual(result.drop_probability, 0.25)
        self.assertEqual(result.breakdown["chain"], 4.5)

    def test_slot_competition(self):
        self.assertEqual(opportunity_cost([[4], [40]], 2, 1), (4, 0))
        self.assertEqual(opportunity_cost([[4], [40]], 0, 1), (0, 0))
        self.assertEqual(opportunity_cost([[10, 20]], 2, 0.5), (12.5, 0))
