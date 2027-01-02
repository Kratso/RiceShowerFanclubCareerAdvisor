"""Packet (decoded msgpack dict) -> RunState, for the Steam Global client.

Field locations are documented, with the evidence, in docs/packet_schema.md.
In short:

* generic career state: `data.chara_info`, `data.home_info.command_info_array`
* Grand Masters: `data.venus_data_set`
  - `venus_chara_info_array`          goddess Insight Levels (9040 Red, 9041 Blue, 9042 Yellow)
  - `spirit_info_array`               the tree: nodes 1-8 fragments, 9-14 crystals, 15 Wisdom
  - `venus_chara_command_info_array`  fragment icon per action (`is_boost` = x2)
  - `command_info_array`              the scenario's extra gains; the real gain is home + this
  - `venus_spirit_active_effect_info_array`  a Wisdom absorbed this turn (begin_turn == turn)

Responses without `chara_info`, and Grand Masters responses without
`home_info` (race replays, event choice previews, the race-continue screens),
are not decision points and return None.
"""
from __future__ import annotations

from typing import Any

from . import calendar as cal
from .events import deck_chains, parse_event
from .master import GODDESS_COLOR, Master, get_master, published, RAMONU_WIT
from .mechanics import MAX_LEVEL, Color, Crystal, Fragment, FragType, tree_flat_bonus
from .state import DISTANCES, GROUNDS, STYLES, Command, FragmentIcon, RunState, SupportOnFacility

# Training command_id -> facility. 60x are the summer-camp versions (603/604/605 checked
# against the gains in the captures; 601/602 follow the same order).
COMMAND_IDS: dict[int, str] = {
    101: "speed", 105: "stamina", 102: "power", 103: "guts", 106: "wit",
    601: "speed", 602: "stamina", 603: "power", 604: "guts", 605: "wit",
}

# params_inc_dec_info_array.target_type -> stat
TARGET_TYPE: dict[int, str] = {1: "speed", 2: "stamina", 3: "power", 4: "guts", 5: "wit", 30: "sp", 10: "energy"}

# home_info command_type -> (id, kind). Training is type 1; ids per command_id below.
#   3: outing (301 normal, 304 summer outing, 390 goddess outing via the Progenitors card)
#   4: race (401 opens the race list), 7: rest (701), 8: infirmary (801)
OUTING_IDS = {301: "outing", 304: "outing", 390: "outing:goddess"}
GODDESS_IDS = (9040, 9041, 9042)


GODDESS_OUTINGS = 5        # one per goddess (any order), then two more with Darley Arabian (card story_step 1, 2)


def goddess_outings(chara: dict) -> tuple[int, Color | None] | None:
    """(outings done, goddess to pick next) from the Progenitors card's evaluation entry.

    Recorded runs: each goddess's story_step goes 0 -> 1 on her first outing, then the card's
    own story_step goes 1 and 2 on two more outings (both picked Darley Arabian). None = no
    Progenitors card in the packet."""
    for e in chara.get("evaluation_info_array") or ():
        group = [g for g in e.get("group_outing_info_array") or () if g.get("chara_id") in GODDESS_IDS]
        if group:
            done = sum(min(g.get("story_step", 0) or 0, 1) for g in group) + (e.get("story_step", 0) or 0)
            pending = [GODDESS_COLOR[g["chara_id"]] for g in group if not g.get("story_step")]
            if done >= GODDESS_OUTINGS:
                return GODDESS_OUTINGS, None
            return done, (pending[0] if pending else Color.RED)
    return None


def goddess_dates(chara: dict) -> frozenset | None:
    """Dates done (gm.dates keys): a goddess's story_step >= 1 after her date; the card's own
    story_step counts dates 4 and 5. None = no Progenitors card in the packet."""
    names = {9040: "darley", 9041: "godolphin", 9042: "byerley"}
    for e in chara.get("evaluation_info_array") or ():
        group = [g for g in e.get("group_outing_info_array") or () if g.get("chara_id") in GODDESS_IDS]
        if group:
            done = {names[g["chara_id"]] for g in group if g.get("story_step")}
            step = e.get("story_step", 0) or 0
            done |= {"students"} if step >= 1 else set()
            done |= {"you"} if step >= 2 else set()
            return frozenset(done)
    return None


def goddess_outing_unlocked(chara: dict) -> bool | None:
    """The goddess outing (command 390) is listed from turn 1, but the game only offers it
    once the Progenitors card's outing is unlocked: its evaluation_info_array entry (the one
    with the goddesses in group_outing_info_array) gets is_outing = 1, around turns 13-20 in
    the recorded runs. Before that the outing button is a regular outing.
    None = the packet has no evaluation info at all (leave the command as listed)."""
    evs = chara.get("evaluation_info_array")
    if not evs:
        return None
    for e in evs:
        group = e.get("group_outing_info_array") or ()
        if any(g.get("chara_id") in GODDESS_IDS for g in group):
            return bool(e.get("is_outing")) or any(g.get("is_outing") for g in group)
    return False
# Nominal energy of non-training actions (the packet gives no preview for them). The scorer
# overrides these from config.yaml `nominal_energy`; values checked on the capture in
# docs/scorer_v2_report.md (rest +50, summer outing +40, race -15, objective race 0,
# goddess outing +31..+50).
NOMINAL_ENERGY = {"rest": 50, "outing": 10, "outing:goddess": 40, "summer_outing": 40, "infirmary": 0, "race": -15}

# venus_chara_command_info_array key for each non-training kind: every outing shares (3, 0).
ICON_KEY = {"outing": (3, 0), "race": (4, 401), "rest": (7, 701)}

FRIENDSHIP_BOND = 80
MAIDEN_GRADE = 800      # single_mode_program grade of maiden races (only for a trainee with no win)
NPC_PARTNER_MIN = 100   # training_partner_id >= 101 are scenario NPCs (Tazuna, Akikawa, Etsuko, ...)

# chara_info.max_<x> -> stat (the trainee's real caps; they rise a little during a GM run)
CAP_KEYS = {"speed": "max_speed", "stamina": "max_stamina", "power": "max_power", "guts": "max_guts", "wit": "max_wiz"}
# chara_info.proper_<group>_<key> -> aptitude key, 1 = G .. 8 = S
APTITUDE_FIELDS = {k: f"proper_{grp}_{k}" for grp, keys in
                   (("distance", DISTANCES), ("running_style", STYLES), ("ground", GROUNDS)) for k in keys}

GM_KEY_HINTS = ("venus", "spirit", "goddess", "grand", "gm_", "wisdom", "fragment")


def find_gm_block(data: dict) -> dict[str, Any]:
    """Return top-level entries whose key looks scenario-specific (exploration helper)."""
    return {k: v for k, v in data.items() if any(h in k.lower() for h in GM_KEY_HINTS) or k.endswith("_data_set")}


_default_master: Master | None = None


def default_master() -> Master:
    """master.mdb from env / config.yaml / the default path, read once; formulas if missing."""
    global _default_master
    if _default_master is None:
        cfg = None
        try:
            from .io import load_config
            cfg = load_config()
        except Exception:       # noqa: BLE001 – no/invalid config: env var or default path
            pass
        _default_master = get_master(config=cfg)
    _default_master = published(_default_master)
    return _default_master


def _params(arr) -> tuple[dict[str, int], int, int]:
    gains: dict[str, int] = {}
    sp = energy = 0
    for p in arr or ():
        t = TARGET_TYPE.get(p.get("target_type"))
        v = p.get("value", 0)
        if t == "sp":
            sp += v
        elif t == "energy":
            energy += v
        elif t:
            gains[t] = gains.get(t, 0) + v
    return gains, sp, energy


def _parse_tree(venus: dict, master: Master) -> tuple[list[Fragment], list[Crystal], Color | None]:
    nodes = {n.get("spirit_num"): n for n in venus.get("spirit_info_array") or ()}
    tree: list[Fragment] = []
    for num in range(1, 9):
        n = nodes.get(num)
        if n is None:
            break                                   # fragments fill 1..8 in order
        ct = master.spirit(n.get("spirit_id", 0))
        if ct is None:
            break
        tree.append(Fragment(*ct))
    crystals: list[Crystal] = []
    for num in range(9, 15):
        n = nodes.get(num)
        if n is None:
            break
        ct = master.spirit(n.get("spirit_id", 0))
        eff = master.effect(n.get("effect_group_id", 0))
        if ct is None:
            break
        bonus = eff[1] if eff else 2
        crystals.append(Crystal(ct[0], ct[1], bonus))
    wisdom = nodes.get(15)
    return tree, crystals, (GODDESS_COLOR.get(wisdom.get("spirit_id"), None) if wisdom else None)


def _icons(venus: dict, master: Master) -> dict[tuple[int, int], FragmentIcon]:
    out = {}
    for c in venus.get("venus_chara_command_info_array") or ():
        ct = master.spirit(c.get("spirit_id", 0))
        if ct is None:
            continue
        out[(c.get("command_type"), c.get("command_id"))] = FragmentIcon(ct[0], ct[1], 2 if c.get("is_boost") else 1)
    return out


def _supports(c: dict, bonds: dict[int, int], cards: dict[int, int], fac: str, master: Master,
              deck: dict | None = None) -> list[SupportOnFacility]:
    hints = set(c.get("tips_event_partner_array") or ())
    out = []
    for pid in c.get("training_partner_array") or ():
        if pid > NPC_PARTNER_MIN:
            continue            # NPCs (reporter, director...): no bond/rainbow value; see packet_schema.md
        card_id = cards.get(pid, pid)
        info = master.card(card_id)
        card_type = info.card_type if info else ""
        bond = bonds.get(pid, 0)
        is_friend = bool(info and info.is_friend)
        out.append(SupportOnFacility(
            card_id=card_id, bond=bond, is_friend=is_friend,
            is_friendship=bool(info) and not is_friend and bond >= FRIENDSHIP_BOND and card_type == fac,
            has_hint=pid in hints, card_type=card_type,
            is_ancestors=bool(info and info.is_ancestors),
            hint_skills=master.card_hint_tags(card_id),
            hint_pool=master.card_hint_pool(card_id),
            hint_levels=master.card_hint_levels(card_id, *(deck or {}).get(pid, (0, 0))),
            hint_stats=dict(master.card_hint_stats.get(card_id, {})),
        ))
    return out


def parse_response(resp: dict, master: Master | None = None) -> RunState | None:
    data = resp.get("data", resp) if isinstance(resp, dict) else None
    if not isinstance(data, dict):
        return None
    chara = data.get("chara_info")
    if not isinstance(chara, dict) or not chara:
        return None
    home = data.get("home_info")
    if not isinstance(home, dict):
        if "venus_data_set" in data or chara.get("scenario_id") == 5:
            return None         # GM race-continue / result screens: not a decision point
        home = {}               # other scenarios: keep the generic fields
    master = master or default_master()
    turn = chara.get("turn", 0)
    stats = {
        "speed": chara.get("speed", 0), "stamina": chara.get("stamina", 0),
        "power": chara.get("power", 0), "guts": chara.get("guts", 0), "wit": chara.get("wiz", 0),
    }
    state = RunState(
        turn=turn, stats=stats,
        energy=chara.get("vital", 0), max_energy=chara.get("max_vital", 100),
        mood=chara.get("motivation", 3), skill_pts=chara.get("skill_point", 0),
        fans=chara.get("fans", 0), scenario_id=chara.get("scenario_id"),
    )
    state.stat_caps = {s: int(chara[k]) for s, k in CAP_KEYS.items() if chara.get(k)}
    state.aptitudes = {a: int(chara[k]) for a, k in APTITUDE_FIELDS.items() if chara.get(k)}
    state.card_id = int(chara.get("card_id") or 0)
    state.chara_name = master.chara_names.get(state.chara_id, "") if state.card_id else ""
    if chara.get("single_mode_chara_id"):
        state.run_id = str(chara["single_mode_chara_id"])
    state.start_time = str(chara.get("start_time") or "")
    state.event = parse_event(data, master)     # Milestone 5: outcomes are attached by gm.events
    if turn in (31, 55):
        effects = data.get("event_effected_factor_array")
        if effects:
            state.inspirations[turn] = frozenset(
                (row["position"], f["factor_id"]) for row in effects
                for f in row.get("factor_info_array") or ())
        elif any(e.get("succession_event_info") is not None
                 for e in data.get("unchecked_event_array") or ()):
            state.inspirations[turn] = None
        state.inspiration_active = bool(state.inspirations)
    result = data.get("command_result")
    # In captured runs 2 is a success and 1 is a failure. Rest and outings
    # also return 2, so only accept known training and summer camp IDs.
    if isinstance(result, dict):
        facility = COMMAND_IDS.get(result.get("command_id"))
        if result.get("result_state") == 2:
            state.successful_training = facility
        elif result.get("result_state") == 1:
            state.failed_training = facility

    venus = data.get("venus_data_set") or {}
    icons: dict[tuple[int, int], FragmentIcon] = {}
    extra: dict[int, tuple[dict[str, int], int, int]] = {}
    if venus:
        levels = {GODDESS_COLOR[v["chara_id"]]: v.get("venus_level", 0)
                  for v in venus.get("venus_chara_info_array") or () if v.get("chara_id") in GODDESS_COLOR}
        state.goddess_levels = {c: levels.get(c, 0) for c in Color}
        state.bursts_done = sum(state.goddess_levels.values())
        # A standalone snapshot cannot distinguish five from six or more uses.
        state.bursts_lower_bound = MAX_LEVEL in state.goddess_levels.values()
        tree, crystals, wisdom = _parse_tree(venus, master)
        activation = next((e for e in venus.get("venus_spirit_active_effect_info_array") or ()
                           if e.get("begin_turn") == turn), None)
        if activation:
            state.activated_wisdom = GODDESS_COLOR.get(activation.get("chara_id")) or wisdom
            if state.activated_wisdom == Color.BLUE:
                state.blue_bonus = {t.value: n for t, n in tree_flat_bonus(tree, crystals).items()}
            # The packet still lists the spent tree until the turn ends; nothing more drops this turn.
            tree, crystals, wisdom = [], [], None
        state.absorbed_this_turn = activation is not None
        state.tree, state.crystals = tree, crystals
        state.wisdom_ready, state.wisdom_color = wisdom is not None, wisdom
        state.sp_bonus_on_board = sum(1 for f in tree if f.type == FragType.SP) + \
            sum(c.bonus for c in crystals if c.type == FragType.SP)
        icons = _icons(venus, master)
        for c in venus.get("command_info_array") or ():
            extra[c.get("command_id")] = _params(c.get("params_inc_dec_info_array"))

    bonds = {e.get("training_partner_id"): e.get("evaluation", 0) for e in chara.get("evaluation_info_array") or ()}
    cards = {s.get("position"): s.get("support_card_id") for s in chara.get("support_card_array") or ()}
    state.race_bonus = master.race_bonus(chara.get("support_card_array"))
    state.fan_bonus = master.fan_bonus(chara.get("support_card_array"))
    state.deck_cards = {cid: bonds.get(pos, 0) for pos, cid in cards.items() if cid}
    state.chains = deck_chains(state, master)
    if master.cards:
        state.deck_charas = {master.cards[cid].chara_id: b for cid, b in state.deck_cards.items()
                             if cid in master.cards and master.cards[cid].chara_id}
    deck = {s.get("position"): (int(s.get("exp") or 0), int(s.get("limit_break_count") or 0))
            for s in chara.get("support_card_array") or ()}
    state.learned_skills = frozenset(k.get("skill_id") for k in chara.get("skill_array") or () if isinstance(k, dict))
    state.skill_levels = {k["skill_id"]: int(k.get("level") or 1) for k in chara.get("skill_array") or ()
                          if isinstance(k, dict) and k.get("skill_id")}
    state.skill_tips = {(t.get("group_id"), t.get("rarity")): t.get("level", 0)
                        for t in chara.get("skill_tips_array") or () if isinstance(t, dict)}
    state.talent_level = int(chara.get("talent_level") or 0)
    state.skill_upgrades = tuple((u.get("condition_id"), u.get("current_count", 0), u.get("total_count", 0))
                                 for u in chara.get("skill_upgrade_info_array") or () if isinstance(u, dict))
    if master.skill_group:
        tips = state.skill_tips
        pool = {sid for cid in cards.values() for sid in master.card_hint_skills.get(cid, ())}
        state.skill_hints = {sid: tips.get(master.skill_group.get(sid), 0) for sid in pool}
    if master.velocity_skills and any(c.get("support_card_id") == RAMONU_WIT for c in chara.get("support_card_array") or ()):
        state.velocity_skills = sum(1 for k in chara.get("skill_array") or ()
                                    if isinstance(k, dict) and k.get("skill_id") in master.velocity_skills)
        tips = {(t.get("group_id"), t.get("rarity")): t.get("level", 0)
                for t in chara.get("skill_tips_array") or () if isinstance(t, dict)}
        state.speed_skill_hints = {sid: lvl for sid in master.velocity_skills
                                   if sid not in state.learned_skills
                                   and (lvl := tips.get(master.skill_group.get(sid), 0))}
    state.race_turns = sorted({r.get("turn") for r in data.get("race_history") or () if isinstance(r, dict) and isinstance(r.get("turn"), int) and r["turn"] < turn})
    state.race_results = sorted((r["turn"], r.get("program_id"), r.get("result_rank"))
                                for r in data.get("race_history") or ()
                                if isinstance(r, dict) and isinstance(r.get("turn"), int) and r["turn"] < turn)
    offer = frozenset(r.get("program_id") for r in data.get("race_condition_array") or () if isinstance(r, dict))
    # The list keeps maiden races after a win (debut included), but the game only lets a trainee
    # without a win enter them: drop them once the trainee has won a race.
    if any(isinstance(r, dict) and r.get("result_rank") == 1 for r in data.get("race_history") or ()):
        offer = frozenset(pid for pid in offer if (master.career_program(pid) or (0, 0, 0, 0))[3] != MAIDEN_GRADE)
    state.races_on_offer = offer
    state.conditions = frozenset(int(x) for x in chara.get("chara_effect_id_array") or () if isinstance(x, int))
    state.run_goals = master.run_goals(chara.get("route_race_id_array"))
    objectives = master.objective_turns(chara.get("route_race_id_array"))
    # The route table is shared with other scenarios: URA finals rows sit on 74/76, where
    # Grand Masters has no race (finals training 73-77, GM race on 78). Keep only turns a
    # race can run on.
    debut = min(objectives) if objectives else None
    objectives = {t: v for t, v in objectives.items() if cal.race_available(t, debut)}
    state.objective_distances = master.objective_distances(chara.get("route_race_id_array"))
    state.objective_turns = sorted(objectives)
    state.objective_programs = dict(objectives)
    state.objective_places = master.objective_places(chara.get("route_race_id_array"))
    if isinstance(home.get("available_continue_num"), int):
        state.continues_left = home["available_continue_num"]
    state.objective_race_next_turn = (turn + 1) in objectives

    cmds = home.get("command_info_array") or ()
    goddess_outing = goddess_outing_unlocked(chara)
    chain = goddess_outings(chara)
    if chain is not None:
        state.goddess_outings_done, state.goddess_outing_pick = chain
        state.goddess_dates_done = goddess_dates(chara)
        if chain[0] >= GODDESS_OUTINGS:
            goddess_outing = False        # all five done: the button is a regular outing again
    state.goddess_outing_open = goddess_outing is not False
    trains_enabled = any(c.get("is_enable") for c in cmds if c.get("command_type") == 1)
    for c in cmds:
        ctype, cid = c.get("command_type"), c.get("command_id")
        enabled = bool(c.get("is_enable", 1))
        gains, sp, energy = _params(c.get("params_inc_dec_info_array"))
        if ctype == 1 and cid in COMMAND_IDS:
            fac = COMMAND_IDS[cid]
            eg, esp, een = extra.get(cid, ({}, 0, 0))
            for s, v in eg.items():
                gains[s] = gains.get(s, 0) + v
            state.commands.append(Command(
                id=fac, kind="train", gains=gains, sp=sp + esp, energy=energy + een,
                fail_rate=c.get("failure_rate", 0) / 100,
                supports=_supports(c, bonds, cards, fac, master, deck),
                fragment=icons.get((1, cid)), enabled=enabled, level=c.get("level", 0) or 0,
            ))
        elif ctype == 3:
            oid = OUTING_IDS.get(cid, "outing")
            if oid == "outing:goddess" and goddess_outing is False:
                continue          # locked or all five done: only the regular outing (301) is on offer
            nominal = NOMINAL_ENERGY["summer_outing" if cid == 304 else oid]
            state.commands.append(Command(
                id=oid, kind="outing", energy=nominal, fragment=icons.get(ICON_KEY["outing"]), enabled=enabled,
                note="summer outing (rest + mood)" if cid == 304 else ("goddess outing" if cid == 390 else ""),
            ))
        elif ctype == 4:
            objective = turn in objectives or (enabled and not trains_enabled)
            note = ""
            if turn in objectives:
                note = f"objective race (program {objectives[turn]})"
            elif turn in master.sprace_turns:
                note = "Grand Masters year-end race"
            state.commands.append(Command(
                id="race", kind="race", energy=0 if objective else NOMINAL_ENERGY["race"], fragment=icons.get(ICON_KEY["race"]),
                enabled=enabled, objective=objective, note=note,
            ))
        elif ctype == 7:
            state.commands.append(Command(
                id="rest", kind="rest", energy=NOMINAL_ENERGY["rest"], fragment=icons.get(ICON_KEY["rest"]),
                enabled=enabled,
            ))
        elif ctype == 8:
            state.commands.append(Command(id="infirmary", kind="infirmary", enabled=enabled))
    return state
