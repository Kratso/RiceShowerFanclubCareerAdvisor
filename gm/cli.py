"""Print advice for a RunState JSON file.

    python -m gm.cli examples/turn_classic_june.json [--config config.yaml]
"""
from __future__ import annotations

import argparse

from .evaluate import advise
from .io import load_config, load_state


def render(adv) -> str:
    lines = [f"== {adv.turn_label} =="]
    if adv.target_color:
        probs = ", ".join(f"{c.value} {p:.0%}" for c, p in adv.wisdom_probs.items() if p > 0)
        lines.append(f"Target colour: {adv.target_color.value.upper()} ({adv.target_reason})   next Wisdom: {probs}")
    p = adv.pace
    slack = "n/a" if p.slack is None else p.slack
    lines.append(f"Pace: {p.bursts_vs_target}; deadline: {p.deadline_reason}; slack {slack} turn(s)"
                 + ("" if p.min_doubles is None else f", needs {p.min_doubles} double(s)"))
    if adv.ancestors_pick:
        lines.append(f"  {adv.ancestors_pick}")
    for s in adv.plan_status[:3]:
        lines.append(f"  plan: {s}")
    if adv.absorb:
        lines.append(f">> {adv.absorb}")
    lines.append("")
    for i, r in enumerate(adv.ranked, 1):
        bd = " ".join(f"{k}={v:+g}" for k, v in r.breakdown.items() if v)
        why = "; ".join(r.reasons)
        lines.append(f"{i}. {r.command.id:<10} {r.score:7.1f}   {bd}")
        if why:
            lines.append(f"   {why}")
    return "\n".join(lines)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("state")
    ap.add_argument("--config")
    a = ap.parse_args()
    print(render(advise(load_state(a.state), load_config(a.config))))


if __name__ == "__main__":
    main()
