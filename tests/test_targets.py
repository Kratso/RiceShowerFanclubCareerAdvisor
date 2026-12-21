"""Milestone 4: per-run targets, projection, pace, the targets endpoint, and the
burst-timing / race-window / config-tolerance fixes that came with it."""
from __future__ import annotations

import copy
import json
import shutil
import tempfile
import unittest
from pathlib import Path

from gm import calendar as cal
from gm import pacing
from gm.evaluate import advise, stat_weight, tomorrow_race_shards
from gm.io import ROOT, load_config, load_state
from gm.mechanics import STAT_CAPS, Color, Fragment, FragType
from gm.serialize import advice_to_dict
from gm.state import STATS, RunState
from gm.targets import (
    TargetStore, build_model, curve_from_dict, distance_category, fallback_curve, project,
    resolve_targets, stat_value, suggest_build, taper,
)
from tests.test_parse import parse

EXAMPLE = ROOT / "examples" / "turn_classic_june.json"
R = Color.RED

try:
    import fastapi  # noqa: F401
    import httpx    # noqa: F401
    HAVE_WEB = True
except ImportError:
    HAVE_WEB = False

# Taiki Shuttle, as in the recorded runs: short A, mile A, middle E, long G.
TAIKI = {"short": 7, "mile": 7, "middle": 3, "long": 1, "nige": 5, "senko": 7, "sashi": 3, "oikomi": 1,
         "turf": 7, "dirt": 7}
TAIKI_OBJECTIVES = [1600, 1600, 1600, 1600, 1600, 1600, 1200, 1600]


def state_with(**kw) -> RunState:
    s = load_state(EXAMPLE)
    for k, v in kw.items():
        setattr(s, k, v)
    return s


class Parsing(unittest.TestCase):
    def test_caps_aptitudes_and_ids_from_packet(self):
        s = parse("t19_mid_tree")
        self.assertEqual(s.stat_caps["speed"], 1509)
        self.assertEqual(set(s.stat_caps), set(STATS))
        self.assertEqual(s.cap("speed"), 1509)
        self.assertEqual(s.aptitudes["mile"], 7)
        self.assertEqual(s.aptitudes["long"], 1)
        self.assertEqual(s.card_id, 101001)
        self.assertEqual(s.chara_id, 1010)
        self.assertEqual(s.run_id, "3944")

    def test_cap_falls_back_to_scenario_default(self):
        s = load_state(EXAMPLE)
        self.assertEqual(s.cap("guts"), STAT_CAPS["guts"])


class Suggestion(unittest.TestCase):
    def setUp(self):
        self.cfg = load_config()

    def test_taiki_tie_broken_by_objectives_to_mile(self):
        sg = suggest_build(state_with(aptitudes=TAIKI, objective_distances=TAIKI_OBJECTIVES), self.cfg)
        self.assertEqual((sg.distance, sg.build), ("mile", "mile"))
        self.assertIn("7 mile", sg.reason)

    def test_tie_goes_the_other_way_with_other_objectives(self):
        sg = suggest_build(state_with(aptitudes=TAIKI, objective_distances=[1200, 1200, 1400, 1600]), self.cfg)
        self.assertEqual(sg.build, "sprint")

    def test_tie_without_objectives_uses_tie_order(self):
        sg = suggest_build(state_with(aptitudes=TAIKI, objective_distances=[]), self.cfg)
        self.assertEqual(sg.build, "mile")       # distance_tie_order starts with mile

    def test_single_best_distance(self):
        apt = dict(TAIKI, middle=8)
        self.assertEqual(suggest_build(state_with(aptitudes=apt), self.cfg).build, "medium")

    def test_inari_three_way_tie_goes_middle(self):
        apt = {"short": 2, "mile": 7, "middle": 7, "long": 7}
        objs = [1800, 2000, 2000, 3200, 2200, 1800, 2000, 2500]
        self.assertEqual(suggest_build(state_with(aptitudes=apt, objective_distances=objs), self.cfg).build, "medium")

    def test_no_aptitudes_no_suggestion(self):
        self.assertIsNone(suggest_build(load_state(EXAMPLE), self.cfg))

    def test_distance_categories(self):
        self.assertEqual([distance_category(m) for m in (1200, 1400, 1600, 1800, 2000, 2400, 2500)],
                         ["short", "short", "mile", "mile", "middle", "middle", "long"])


class OverrideOrder(unittest.TestCase):
    def setUp(self):
        self.cfg = load_config()
        self.tmp = Path(tempfile.mkdtemp())
        self.store = TargetStore(self.tmp / "targets.json")
        self.state = state_with(aptitudes=TAIKI, objective_distances=TAIKI_OBJECTIVES, card_id=101001,
                                run_id="3945", stat_caps={"speed": 1509, "stamina": 1416, "power": 1516,
                                                          "guts": 1327, "wit": 1300})

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_order(self):
        cfg = self.cfg
        t = resolve_targets(load_state(EXAMPLE), cfg, self.store)
        self.assertEqual((t.source, t.build), ("config", cfg["build"]))
        t = resolve_targets(self.state, cfg, self.store)
        self.assertEqual((t.source, t.build), ("suggestion", "mile"))
        self.store.set_character(1010, {"build": "long", "stats": {"guts": 800}})
        t = resolve_targets(self.state, cfg, self.store)
        self.assertEqual((t.source, t.build, t.stats["guts"]), ("character", "long", 800))
        self.store.set_run("3945", {"build": "sprint", "stats": {"speed": 1400}, "sp": 1500})
        t = resolve_targets(self.state, cfg, self.store)
        self.assertEqual((t.source, t.build, t.stats["speed"], t.sp), ("override", "sprint", 1400, 1500))
        self.assertEqual(t.stats["stamina"], cfg["builds"]["sprint"]["stamina"])   # rest from the preset
        self.store.set_run("3945", None)
        self.assertEqual(resolve_targets(self.state, cfg, self.store).source, "character")
        cfg2 = copy.deepcopy(cfg)
        cfg2["targets"]["suggest"] = False
        self.store.set_character(1010, None)
        self.assertEqual(resolve_targets(self.state, cfg2, self.store).source, "config")

    def test_targets_clamped_to_caps(self):
        self.store.set_run("3945", {"stats": {"wit": 1600, "speed": 1600}})
        t = resolve_targets(self.state, self.cfg, self.store)
        self.assertEqual((t.stats["wit"], t.stats["speed"]), (1300, 1509))
        self.assertEqual(set(t.clamped), {"wit", "speed"})


class Taper(unittest.TestCase):
    TP = {"start": 0.9, "end": 1.15, "floor": 0.1, "cap_fade": 40}

    def test_monotone_and_bounded(self):
        for target, cap in ((600, 1300), (1300, 1300), (1200, 1500), (50, 1200)):
            prev = 2.0
            for v in range(0, cap + 50, 5):
                m = taper(v, target, cap, self.TP)
                self.assertLessEqual(m, prev + 1e-12, (target, cap, v))
                self.assertGreaterEqual(m, 0.0)
                prev = m
            self.assertEqual(taper(cap, target, cap, self.TP), 0.0)

    def test_shape(self):
        self.assertEqual(taper(500, 1000, 1500, self.TP), 1.0)          # well below
        mid = taper(1000, 1000, 1500, self.TP)
        self.assertTrue(0.1 < mid < 1.0)                                 # tapering through the target
        self.assertAlmostEqual(taper(1200, 1000, 1500, self.TP), 0.1)  # near zero just past it

    def test_power_fully_charged(self):
        cfg = load_config()
        s = state_with(stats={"speed": 900, "stamina": 600, "power": 1350, "guts": 500, "wit": 700},
                       stat_caps={"power": 1600})
        m = build_model(s, cfg, resolve_targets(s, cfg))
        m.targets.stats["power"] = m.lines["power"].target = 1500
        self.assertLess(m.weight_at("power", 1350), 0.3 * m.weight_at("power", 1200))

    def test_points_past_1200_count_half(self):
        cfg = load_config()
        cfg["stat_pressure"] = {"enabled": False}      # the Milestone 4 model halves; pressure bands don't
        s = state_with(stats={"speed": 1100, "stamina": 600, "power": 900, "guts": 500, "wit": 700},
                       stat_caps={"speed": 1800})
        m = build_model(s, cfg, resolve_targets(s, cfg))
        m.targets.stats["speed"] = m.lines["speed"].target = 1700     # far from the taper
        self.assertAlmostEqual(m.weight_at("speed", 1250), 0.5 * m.weight_at("speed", 1150), places=6)
        cfg["targets"]["half_value_above"] = 0
        m = build_model(s, cfg, resolve_targets(s, cfg))
        m.targets.stats["speed"] = m.lines["speed"].target = 1700
        self.assertAlmostEqual(m.weight_at("speed", 1250), m.weight_at("speed", 1150), places=6)

    def test_stat_value_is_the_integral(self):
        cfg = load_config()
        s = load_state(EXAMPLE)
        advise(s, cfg)
        v = stat_value(s, "speed", 20, cfg)
        self.assertAlmostEqual(v, 20 * stat_weight("speed", s, cfg), delta=0.5)
        self.assertLess(stat_value(s, "speed", 2000, cfg), 2000 * stat_weight("speed", s, cfg))


class Projection(unittest.TestCase):
    CURVE = {"last_turn": 78, "start": {s: 100 for s in STATS},
             "gains": {str(t): {**{s: (5.0 if t <= 40 else 15.0) for s in STATS}, "sp": 30} for t in range(2, 79)}}

    def test_projection_on_a_fixture_curve(self):
        cfg = load_config()
        curve = curve_from_dict(self.CURVE)
        # turn 40: the run has 295 speed (= 100 + 39 x 5, exactly the curve's pace) and 392 power (1.5x: 100 + 39 x 7.5).
        s = RunState(turn=40, stats={"speed": 295, "stamina": 295, "power": 392, "guts": 295, "wit": 295}, energy=50)
        pr = project(s, curve, cfg)
        self.assertAlmostEqual(curve.shape(40), 3.0, places=6)     # 15/turn after vs 5/turn before
        self.assertEqual(pr["speed"][0], 295 + 38 * 15)            # w = 1 after projection_ramp
        self.assertAlmostEqual(pr["power"][0], 392 + 855, delta=2)   # ~1.5 x 38 x 15
        self.assertAlmostEqual(curve.progress(40), 195 / (195 + 38 * 15), places=6)

    def test_early_turns_lean_on_the_curve_and_caps_hold(self):
        cfg = load_config()
        curve = curve_from_dict(self.CURVE)
        s = RunState(turn=1, stats={s: 100 for s in STATS}, energy=50, stat_caps={"speed": 400})
        pr = project(s, curve, cfg)
        self.assertEqual(pr["stamina"][0], 100 + curve.remaining(1, "stamina"))
        self.assertEqual(pr["speed"][0], 400)

    def test_pace_status_and_boost(self):
        cfg = load_config()
        curve = curve_from_dict(self.CURVE)
        s = RunState(turn=40, stats={"speed": 295, "stamina": 120, "power": 900, "guts": 295, "wit": 295}, energy=50)
        m = build_model(s, cfg, resolve_targets(s, cfg), curve=curve)
        self.assertEqual(m.lines["stamina"].pace, "behind")
        self.assertEqual(m.lines["power"].pace, "ahead")
        self.assertGreater(m.lines["stamina"].boost, 1.0)
        self.assertEqual(m.lines["power"].boost, 1.0)

    def test_fallback_curve_without_file(self):
        cfg = copy.deepcopy(load_config())
        cfg["targets"]["pace_curve"] = "no/such/file.json"
        s = load_state(EXAMPLE)
        adv = advise(s, cfg)
        self.assertIn("fallback", adv.stats.curve_source)
        self.assertGreater(fallback_curve().shape(40), 1.0)


class ConfigTolerance(unittest.TestCase):
    def test_partial_and_stale_config_still_advises(self):
        """A running panel re-reads config.yaml on every state (bug: KeyError 'over_target')."""
        full = load_config()
        variants = [{}, {"weights": {"hint": 10}}]
        for drop in (("weights", "over_target"), ("weights", "energy_low"), ("absorb", "red_hold_far_max"),
                     ("fragments", "avg_per_turn"), ("pacing", None), ("builds", None), ("targets", None)):
            cfg = copy.deepcopy(full)
            if drop[1] is None:
                cfg.pop(drop[0], None)
            else:
                cfg.get(drop[0], {}).pop(drop[1], None)
            variants.append(cfg)
        for name in ("turn_classic_june", "turn46_red_full", "turn29_blue_ready", "turn03_junior"):
            for cfg in variants:
                s = load_state(ROOT / "examples" / f"{name}.json")
                adv = advise(s, cfg)
                self.assertTrue(adv.ranked, name)
                json.dumps(advice_to_dict(s, adv, cfg))


class BurstTiming(unittest.TestCase):
    def setUp(self):
        self.cfg = load_config()

    def red_ready(self, turn):
        s = load_state(EXAMPLE)
        s.turn, s.tree, s.wisdom_ready, s.wisdom_color, s.energy = turn, [Fragment(R, FragType.SPD)] * 8, True, R, 80
        return s

    def test_fresh_tree_can_fill(self):
        self.assertFalse(pacing.fresh_tree_can_fill(68, 72))   # 69-71: 3 turns, 6 shards max
        self.assertFalse(pacing.fresh_tree_can_fill(44, 48))
        self.assertTrue(pacing.fresh_tree_can_fill(43, 48))    # 44-47: 4 turns
        self.assertEqual(pacing.full_by(72), 71)

    def test_run3_t68_holds_red_for_72(self):
        """Run 3: Red ready on 68; absorbing lost the 72 burst (the new tree filled on 73)."""
        adv = advise(self.red_ready(68), self.cfg)
        self.assertTrue(adv.ranked[0].hold, adv.absorb)
        self.assertIn("Hold RED", adv.absorb)
        hold = next(r for r in adv.ranked if r.hold)
        self.assertGreater(hold.breakdown["wait"], 0)

    def test_far_hold_is_capped(self):
        cfg = copy.deepcopy(self.cfg)
        cfg["absorb"]["red_hold_far_max"] = 3
        hold = next(r for r in advise(self.red_ready(68), cfg).ranked if r.hold)
        self.assertEqual(hold.breakdown["wait"], 0)

    def test_deadline_text_says_full_by(self):
        p = pacing.pace(66, 5, False, 9)
        self.assertEqual(p.deadline, 72)
        self.assertIn("tree full by turn 71, pop on 72", p.deadline_reason)
        p = pacing.pace(30, 0, False, 4)
        self.assertIn("tree full by turn", p.deadline_reason)

    def test_reachable_anchor_excludes_the_pop_turn(self):
        # 3 collection turns (69-71) can't take 8 shards: 72 is out of reach, plan for 78.
        anchor, note = pacing.reachable_anchor(69, 0, False, False)
        self.assertEqual(anchor, 78)
        self.assertIn("72 out of reach", note)
        # 7 shards on 71 needs one more shard on 71 itself: still reachable.
        self.assertEqual(pacing.reachable_anchor(71, 7, False, False)[0], 72)


class RaceWindow(unittest.TestCase):
    def test_race_available(self):
        self.assertFalse(cal.race_available(5))                 # before the debut (default 12)
        self.assertTrue(cal.race_available(12))
        self.assertFalse(cal.race_available(11, debut_turn=12))
        self.assertTrue(cal.race_available(72))
        self.assertTrue(all(not cal.race_available(t) for t in range(73, 78)))
        self.assertTrue(cal.race_available(78))

    def test_no_race_shards_tomorrow_in_finals_or_before_gm_race(self):
        s = load_state(EXAMPLE)
        s.objective_race_next_turn = True
        for turn, expect in ((33, True), (73, False), (75, False), (77, False), (5, False)):
            s.turn = turn
            self.assertEqual(tomorrow_race_shards(s), expect, turn)


@unittest.skipUnless(HAVE_WEB, "fastapi/httpx not installed")
class Endpoint(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.file = self.tmp / "state.json"
        shutil.copy(EXAMPLE, self.file)
        self.store = self.tmp / "targets.json"

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_post_saves_override_and_rescores(self):
        from fastapi.testclient import TestClient

        from capture.source import JsonReplay
        from web.app import create_app

        def speed_score(c):
            acts = c.get("/api/latest").json()["advice"]["data"]["actions"]
            return next(a["score"] for a in acts if a["label"] == "speed")

        with TestClient(create_app(JsonReplay(self.file), store_path=self.store)) as c:
            before = c.get("/api/latest").json()["advice"]["data"]
            self.assertEqual(before["targets"]["source"], "config")
            s0 = speed_score(c)
            r = c.post("/api/targets", json={"build": "long", "stats": {"speed": 300}, "sp": 1500})
            self.assertEqual(r.status_code, 200, r.text)
            body = r.json()
            self.assertEqual(body["targets"]["source"], "override")
            self.assertEqual(body["targets"]["build"], "long")
            self.assertEqual(next(x for x in body["stats"] if x["stat"] == "speed")["target"], 300)
            self.assertLess(speed_score(c), s0)          # speed is past its new target: re-ranked
            saved = json.loads(self.store.read_text(encoding="utf-8"))
            self.assertEqual(saved["runs"]["manual"]["stats"], {"speed": 300})
            self.assertEqual(c.post("/api/targets", json={"stats": {"pace": 1}}).status_code, 400)
            self.assertEqual(c.post("/api/targets", json={"build": "nope"}).status_code, 400)
            self.assertEqual(c.post("/api/targets", json={"stats": {"wit": "x"}}).status_code, 400)
            self.assertEqual(c.post("/api/targets", json={"scope": "character"}).status_code, 400)  # no chara id
            r = c.post("/api/targets", json={"reset": True})
            self.assertEqual(r.json()["targets"]["source"], "config")
            self.assertAlmostEqual(speed_score(c), s0)

    def test_run_setup_picker(self):
        """The run-start picker saves type / distance / style for the run; the distance picks
        the preset (Stamina requirement) and a later targets edit keeps the goal."""
        from fastapi.testclient import TestClient

        from capture.source import JsonReplay
        from web.app import create_app

        with TestClient(create_app(JsonReplay(self.file), store_path=self.store)) as c:
            g0 = c.get("/api/latest").json()["advice"]["data"]["targets"]["goal"]
            self.assertFalse(g0["picked"])
            goal = {"type": "tt", "distance": "long", "style": "oikomi"}
            r = c.post("/api/targets", json={"goal": goal})
            self.assertEqual(r.status_code, 200, r.text)
            t = r.json()["targets"]
            self.assertTrue(t["goal"]["picked"])
            self.assertEqual((t["goal"]["distance"], t["goal"]["style"], t["build"]), ("long", "oikomi", "long"))
            self.assertEqual(t["sp"]["target"], load_config()["goal"]["sp"]["tt"])
            r = c.post("/api/targets", json={"stats": {"guts": 700}})
            self.assertEqual(r.json()["targets"]["goal"]["style"], "oikomi")   # kept
            self.assertEqual(c.post("/api/targets", json={"goal": {"style": "fast"}}).status_code, 400)
            r = c.post("/api/targets", json={"goal": {"event": "cm-24", "variant": "", "style": "sashi"}})
            t = r.json()["targets"]
            self.assertEqual((t["goal"]["event"], t["goal"]["distance"], t["goal"]["type"]), ("cm-24", "long", "cm"))
            self.assertIn("cm-23", [e["key"] for e in t["events"]])
            self.assertEqual(c.post("/api/targets", json={"goal": {"event": "cm-99"}}).status_code, 400)
            self.assertEqual(c.post("/api/targets", json={"goal": {"event": "cm-23", "variant": "x"}}).status_code, 400)


class StatPressure(unittest.TestCase):
    def setUp(self):
        self.cfg = load_config()
        self.cfg["stat_pressure"]["enabled"] = True
        self.s = state_with(stats={"speed": 900, "stamina": 500, "power": 700, "guts": 400, "wit": 600},
                            stat_caps={"speed": 1500, "stamina": 1400, "power": 1500, "guts": 1300, "wit": 1600})

    def model(self):
        return build_model(self.s, self.cfg, resolve_targets(self.s, self.cfg))

    def test_order(self):
        """Speed > Stamina required > Power<1200 > Wit<1300 > Power 1200-1300 > Guts > Wit>1300 > Power>1300."""
        m = self.model()
        for ln in m.lines.values():
            ln.boost = 1.0
        req = m.lines["stamina"].target
        seq = [m.weight_at("speed", 1000), m.weight_at("stamina", req - 100), m.weight_at("power", 1000),
               m.weight_at("wit", 900), m.weight_at("power", 1250), m.weight_at("guts", 800),
               m.weight_at("wit", 1400), m.weight_at("power", 1450)]
        self.assertEqual(seq, sorted(seq, reverse=True))
        self.assertLess(m.weight_at("stamina", req + 100), m.weight_at("guts", 800))

    def test_targets(self):
        m = self.model()
        self.assertEqual(m.targets.stats["speed"], 1500 - 60)
        self.assertEqual(m.targets.stats["power"], 1200)
        self.assertEqual(m.targets.stats["wit"], 1300)
        front = m.targets.stats["stamina"]
        self.cfg["goal"]["style"] = "oikomi"
        self.assertEqual(self.model().targets.stats["stamina"], front - 75)
        self.cfg["goal"]["type"] = "tt"
        self.assertEqual(self.model().targets.sp, self.cfg["goal"]["sp"]["tt"])

    def test_tt_line(self):
        """TT: Speed 1450, Stamina 400/600/800/1000 (-50 backliners), Power 1300 (1150 long),
        Guts 600 (900 short), Wit 1300, SP 3500; Power / Guts thresholds move with them."""
        self.cfg["goal"].update(type="tt", style="senko")
        want = {"short": (400, 1300, 900), "mile": (600, 1300, 600), "middle": (800, 1300, 600),
                "long": (1000, 1150, 600)}
        for dist, (sta, pow_, guts) in want.items():
            self.cfg["goal"]["distance"] = dist
            m = self.model()
            st = m.targets.stats
            self.assertEqual((st["speed"], st["stamina"], st["power"], st["guts"], st["wit"]),
                             (1450, sta, pow_, guts, 1300), dist)
            self.assertEqual(m.targets.sp, 3500)
            self.assertEqual(m.targets.bands["power"][0][0], pow_)
            self.assertEqual(m.targets.bands["guts"][0][0], guts)
            self.assertLess(m.weight_at("guts", guts + 100), m.weight_at("guts", guts - 100))
        self.cfg["goal"]["style"] = "oikomi"
        self.assertEqual(self.model().targets.stats["stamina"], 1000 - 50)
        self.cfg["goal"]["type"] = "cm"
        self.assertEqual(self.model().targets.stats["speed"], 1500 - 60)   # CM unchanged

    def test_event_line(self):
        """A picked PvP event's line: Stamina = its requirement, Power / Wit / Guts thresholds move."""
        from gm.targets import event_line, pvp_events, targets_from_entry
        ev = pvp_events(self.cfg)
        self.assertEqual(event_line(ev["cm-24"], "sashi")["stamina"], 1200)          # "1200+1-2 Gold"
        self.assertEqual(event_line(ev["cm-23"], "senko", "Guts Build")["guts"], 1150)
        self.assertEqual(event_line(ev["loh-2"], "nige", "Runaway")["stamina"], 1000)
        self.assertEqual(event_line(ev["loh-2"], "senko")["stamina"], 400)          # front-only row skipped
        t = targets_from_entry(self.s, self.cfg, {"goal": {"event": "cm-23", "style": "oikomi"}}, "override", "", None)
        self.assertEqual((t.goal.kind, t.goal.distance, t.goal.picked), ("cm", "middle", True))
        self.assertEqual((t.stats["stamina"], t.stats["power"], t.stats["wit"]), (800, 1200, 1100))
        m = build_model(self.s, self.cfg, t)
        for ln in m.lines.values():
            ln.boost = 1.0
        self.assertGreater(m.weight_at("power", 1150), 0.85)        # below the event's 1200: full band
        self.assertLess(m.weight_at("power", 1250), 0.6)
        self.assertGreater(m.weight_at("guts", 500), m.weight_at("guts", 700))   # past 600+: lower band

    def test_hint_relevance(self):
        from gm.master import ANY_SKILL, SkillTags
        from gm.targets import run_goal
        self.cfg["goal"].update(style="senko", distance="mile")
        g = run_goal(self.s, self.cfg)
        self.assertEqual(g.hint_relevance(ANY_SKILL, 0.1), 1.0)
        self.assertEqual(g.hint_relevance(SkillTags(distances=frozenset({"mile", "middle"})), 0.1), 1.0)
        self.assertEqual(g.hint_relevance(SkillTags(styles=frozenset({"oikomi"})), 0.1), 0.1)
        self.assertEqual(g.hint_relevance(SkillTags(distances=frozenset({"long"})), 0.1), 0.1)


if __name__ == "__main__":
    unittest.main()
