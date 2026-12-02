"""Goddess plan: which colour the next Divine Wisdom should be."""
from __future__ import annotations

from dataclasses import dataclass

from .mechanics import Color


@dataclass(frozen=True)
class Milestone:
    color: Color
    level: int
    by_turn: int


def load_plan(cfg: dict) -> list[Milestone]:
    return sorted(
        (Milestone(Color(m["color"]), int(m["level"]), int(m["by_turn"])) for m in cfg.get("goddess_plan", [])),
        key=lambda m: m.by_turn,
    )


def unmet(plan: list[Milestone], levels: dict[Color, int]) -> list[Milestone]:
    return [m for m in plan if levels.get(m.color, 0) < m.level]


def desired_color(plan: list[Milestone], levels: dict[Color, int]) -> Color | None:
    """Colour of the earliest unmet milestone (overdue ones come first by sort order)."""
    todo = unmet(plan, levels)
    return todo[0].color if todo else None


def status_lines(plan: list[Milestone], levels: dict[Color, int], turn: int) -> list[str]:
    out = []
    for m in unmet(plan, levels):
        have = levels.get(m.color, 0)
        flag = "OVERDUE" if turn > m.by_turn else f"{m.by_turn - turn} turns left"
        out.append(f"{m.color.value} {have}/{m.level} by turn {m.by_turn} ({flag})")
    return out
