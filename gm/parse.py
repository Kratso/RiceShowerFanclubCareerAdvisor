"""Packet (decoded msgpack dict) -> RunState.

STATUS: skeleton. The generic career keys below follow what UmaLauncher reads
on JP/Global, but every name is marked VERIFY until checked against your own
captures with `python tools/dump_keys.py`. The GM-specific block is unknown
until Phase 0 finds it; `find_gm_block` locates candidates for you.
"""
from __future__ import annotations

from typing import Any

from .state import Command, RunState, SupportOnFacility

# VERIFY: command_id -> facility. Scenario-specific ids differ from URA's 101..106.
COMMAND_IDS: dict[int, str] = {
    101: "speed", 105: "stamina", 102: "power", 103: "guts", 106: "wit",
}

# VERIFY: params_inc_dec_info_array.target_type -> stat
TARGET_TYPE: dict[int, str] = {1: "speed", 2: "stamina", 3: "power", 4: "guts", 5: "wit", 30: "sp", 10: "energy"}

GM_KEY_HINTS = ("venus", "spirit", "goddess", "grand", "gm_", "wisdom", "fragment")


def find_gm_block(data: dict) -> dict[str, Any]:
    """Return top-level entries whose key looks scenario-specific."""
    return {k: v for k, v in data.items() if any(h in k.lower() for h in GM_KEY_HINTS) or k.endswith("_data_set")}


def parse_response(resp: dict) -> RunState | None:
    data = resp.get("data", resp)
    chara = data.get("chara_info")                          # VERIFY
    if not chara:
        return None
    stats = {
        "speed": chara.get("speed", 0), "stamina": chara.get("stamina", 0),
        "power": chara.get("power", 0), "guts": chara.get("guts", 0), "wit": chara.get("wiz", 0),
    }
    state = RunState(
        turn=chara.get("turn", 0),
        stats=stats,
        energy=chara.get("vital", 0),
        max_energy=chara.get("max_vital", 100),
        mood=chara.get("motivation", 3),
        skill_pts=chara.get("skill_point", 0),
        fans=chara.get("fans", 0),
        scenario_id=chara.get("scenario_id"),
    )
    bonds = {e.get("training_partner_id"): e.get("evaluation", 0)      # VERIFY
             for e in chara.get("evaluation_info_array", [])}
    home = data.get("home_info", {})
    for c in home.get("command_info_array", []):                     # VERIFY
        fac = COMMAND_IDS.get(c.get("command_id"))
        if not fac:
            continue
        gains, sp, energy = {}, 0, 0
        for p in c.get("params_inc_dec_info_array", []):
            t = TARGET_TYPE.get(p.get("target_type"))
            if t == "sp":
                sp += p.get("value", 0)
            elif t == "energy":
                energy += p.get("value", 0)
            elif t:
                gains[t] = gains.get(t, 0) + p.get("value", 0)
        hints = set(c.get("tips_event_partner_array", []))
        supports = [SupportOnFacility(card_id=pid, bond=bonds.get(pid, 0), has_hint=pid in hints)
                    for pid in c.get("training_partner_array", [])]
        state.commands.append(Command(
            id=fac, kind="train", gains=gains, sp=sp, energy=energy,
            fail_rate=c.get("failure_rate", 0) / 100, supports=supports,
            enabled=bool(c.get("is_enable", 1)),
        ))
    # TODO(Phase 0): fill tree, crystals, goddess levels, wisdom_ready, per-command
    # fragment icons and friendship flags from the GM block found by find_gm_block().
    return state
