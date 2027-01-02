"""Load config and hand-written RunState JSON (for testing before packets work)."""
from __future__ import annotations

import json
from pathlib import Path

import yaml

from .mechanics import Color, Crystal, Fragment, FragType
from .state import Command, FragmentIcon, RunState, SupportOnFacility

from gm.paths import ROOT  # noqa: E402  (GM_HOME in the desktop app)


def load_config(path: str | Path | None = None) -> dict:
    with open(path or ROOT / "config.yaml", encoding="utf-8") as f:
        return yaml.safe_load(f)


def _frag(d: dict) -> Fragment:
    return Fragment(Color(d["color"]), FragType(d["type"]))


def state_from_dict(d: dict) -> RunState:
    cmds = []
    for c in d.get("commands", []):
        icon = c.get("fragment")
        cmds.append(Command(
            id=c["id"], kind=c["kind"], gains=c.get("gains", {}), sp=c.get("sp", 0),
            energy=c.get("energy", 0), fail_rate=c.get("fail_rate", 0.0),
            supports=[SupportOnFacility(**s) for s in c.get("supports", [])],
            fragment=FragmentIcon(Color(icon["color"]), FragType(icon["type"]), icon.get("count", 1)) if icon else None,
            enabled=c.get("enabled", True), objective=c.get("objective", False), note=c.get("note", ""),
            level=c.get("level", 0),
        ))
    return RunState(
        turn=d["turn"], stats=d["stats"], energy=d["energy"], max_energy=d.get("max_energy", 100),
        successful_training=d.get("successful_training"),
        failed_training=d.get("failed_training"),
        absorbed_this_turn=bool(d.get("activated_wisdom")),
        activated_wisdom=Color(d["activated_wisdom"]) if d.get("activated_wisdom") else None,
        mood=d.get("mood", 3), skill_pts=d.get("skill_pts", 0), fans=d.get("fans", 0),
        fan_bonus=d.get("fan_bonus"),
        tree=[_frag(f) for f in d.get("tree", [])],
        crystals=[Crystal(Color(c["color"]), FragType(c["type"]), c["bonus"]) for c in d.get("crystals", [])],
        goddess_levels={c: d.get("goddess_levels", {}).get(c.value, 0) for c in Color},
        wisdom_ready=d.get("wisdom_ready", False), commands=cmds,
        objective_race_next_turn=d.get("objective_race_next_turn", False),
        bursts_done=d.get("bursts_done"), sp_bonus_on_board=d.get("sp_bonus_on_board", 0),
        year_start_bursts=d.get("year_start_bursts"), bursts_lower_bound=d.get("bursts_lower_bound", False),
        wisdom_color=Color(d["wisdom_color"]) if d.get("wisdom_color") else None,
        stat_caps=dict(d.get("stat_caps", {})), aptitudes=dict(d.get("aptitudes", {})),
        card_id=d.get("card_id", 0), chara_name=d.get("chara_name", ""), run_id=str(d.get("run_id", "")),
        start_time=d.get("start_time", ""), objective_distances=list(d.get("objective_distances", [])),
        objective_turns=list(d.get("objective_turns", [])),
    )


def load_state(path: str | Path) -> RunState:
    with open(path, encoding="utf-8") as f:
        return state_from_dict(json.load(f))
