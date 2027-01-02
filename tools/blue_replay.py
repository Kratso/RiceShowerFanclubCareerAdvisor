"""Replay Blue-ready decisions and refreshed boards. Run python -m tools.blue_replay."""
import csv
import os
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from copy import copy
from itertools import islice
from pathlib import Path
from unittest.mock import patch

from gm import evaluate as ev, runlog
from gm.io import load_config
from gm.mechanics import Color
from gm.parse import default_master, parse_response
from gm.state import STATS

OUT = Path("build/blue-replay")
MODES = ("stable", "previous", "experimental", "observed_wait")


def read_packets(files):
    """Overlap capture I/O without reordering decisions or keeping the archive in memory."""
    def decode(path):
        return next(runlog.iter_packets([path]), None)

    paths = iter(files)
    with ThreadPoolExecutor(max_workers=8) as pool:
        while batch := list(islice(paths, 256)):
            yield from filter(None, pool.map(decode, batch))


def captures(folders, master):
    """Keep the latest observed action per career/turn, paired with the same activation."""
    seen = {}
    for folder in folders:
        refreshed = {}
        files = runlog.CaptureFiles(folder)
        print(folder.parent.name, len(files), flush=True)

        def packets():
            for packet in read_packets(files):
                if packet.kind == "R":
                    data = packet.data.get("data", packet.data)
                    if isinstance(data, dict) and (data.get("venus_data_set") or {}).get(
                            "venus_spirit_active_effect_info_array") and not data.get("command_result"):
                        s = parse_response(packet.data, master)
                        if s and s.activated_wisdom == Color.BLUE and not s.event and s.commands:
                            refreshed.setdefault((s.run_id, s.turn), (packet.ns, s))
                yield packet

        for d in runlog.turn_decisions(packets(), master):
            if not d.run_id or d.state.scenario_id != 5 or d.state.wisdom_color != Color.BLUE:
                continue
            key = d.run_id, d.turn
            if key in seen and seen[key][0].ns >= d.ns:
                continue
            post = None
            if d.absorbed == Color.BLUE and key in refreshed:
                ns, s = refreshed[key]
                if ns < d.ns and s.stats == d.state.stats:
                    post = s
            seen[key] = d, post
    return sorted(seen.values(), key=lambda x: x[0].ns)


def configs(cfg):
    cfg = dict(cfg, stable_wisdom=False, pacing=dict(cfg.get("pacing", {}), rae=False))
    previous = dict(cfg, advisor="experimental", absorb=dict(cfg.get("absorb", {}), blue_trial=False))
    trial = dict(cfg.get("absorb", {}), blue_trial=True, blue_observed_wait=False)
    return dict(stable=dict(cfg, advisor="stable"), previous=previous,
                experimental=dict(cfg, advisor="experimental", absorb=trial),
                observed_wait=dict(cfg, advisor="experimental", absorb=dict(trial, blue_observed_wait=True)))


def replay(samples, cfg):
    modes = configs(cfg)
    careers, rows, options = {}, [], []
    omitted = Counter()
    for d, post in samples:
        career = careers.setdefault(d.run_id, len(careers) + 1)
        for stage, state in (("ready", d.state), ("refreshed", post)):
            if state is None:
                continue
            choice = d.label if stage == "ready" else d.action
            ranked = {name: ev.advise(copy(state), c).ranked for name, c in modes.items()}
            if any(len(rs) < 2 or not any(r.label == choice for r in rs) for rs in ranked.values()):
                omitted[stage] += 1
                continue
            idx = dict(career=career, turn=d.turn, stage=stage)
            row = dict(idx, energy=state.energy, player=choice, action=d.action,
                       goal=int(any(c.enabled and c.objective for c in state.commands)))
            for mode, rs in ranked.items():
                top = rs[0]
                row[mode] = top.label
                row[mode + "_action"] = top.command.id
                row[mode + "_rank"] = next(i for i, r in enumerate(rs, 1) if r.label == choice)
                row[mode + "_gap"] = round(top.score - rs[1].score, 2)
                if stage == "ready":
                    row[mode + "_if_blue"] = next(r.command.id for r in rs if r.absorb == Color.BLUE)
                for r in rs:
                    options.append(dict(idx, mode=mode, label=r.label, score=r.score,
                                        **{k: r.breakdown.get(k, 0) for k in (
                                            "active", "hints", "bond", "blue_unlock", "blue_event",
                                            "pure_passion", "wait", "race_wait", "hold_cost")},
                                        reasons=" | ".join(r.reasons)))
            rows.append(row)
    print("Omitted single/unranked", omitted)
    return rows, options


def two_step(rows, mode):
    """Timing must match first. Only use the refreshed pick after a shared activation."""
    refreshed = {(r["career"], r["turn"]): r[mode] for r in rows if r["stage"] == "refreshed"}
    total = matched = activated = switched = 0
    for r in rows:
        if r["stage"] != "ready":
            continue
        after = refreshed.get((r["career"], r["turn"]))
        if r["player"].startswith("hold"):
            matched += r[mode] == r["player"]
        elif after is None:
            continue
        elif r[mode].startswith("absorb"):
            activated += 1
            switched += r[mode + "_action"] != after
            matched += r["action"] == after
        total += 1
    return matched, total, switched, activated


def summary(rows):
    for mode in MODES:
        print(mode, "two-step matches/boards/action switches/shared activations", *two_step(rows, mode))
    for stage in ("ready", "refreshed"):
        sample = [r for r in rows if r["stage"] == stage]
        print(stage, len(sample), "careers", len({r["career"] for r in sample}))
        train = [r for r in sample if r["action"] in STATS]
        print("player trainings", len(train), "player holds", sum(r["player"].startswith("hold") for r in sample))
        for mode in MODES:
            print(mode, "hold/timing/action/exact/top2/training",
                  sum(r[mode].startswith("hold") for r in sample),
                  sum(r[mode].startswith("hold") == r["player"].startswith("hold") for r in sample),
                  sum(r[mode + "_action"] == r["action"] for r in sample),
                  sum(r[mode] == r["player"] for r in sample),
                  sum(r[mode + "_rank"] <= 2 for r in sample),
                  sum(r[mode + "_action"] == r["action"] for r in train))
        for base in MODES[:2]:
            changed = [r for r in sample if r[base] != r["experimental"]]
            print("vs", base, "changes/gained/lost", len(changed),
                  sum(r["player"] == r["experimental"] for r in changed),
                  sum(r["player"] == r[base] for r in changed),
                  "action changes", sum(r[base + "_action"] != r["experimental_action"] for r in changed))
            if stage == "ready":
                print("timing changes", Counter((r[base].startswith("hold"), r["player"].startswith("hold"))
                      for r in changed if r[base].startswith("hold") != r["experimental"].startswith("hold")))


def main():
    master = default_master()
    if not master.available:
        raise RuntimeError("Blue replay requires the local game database")
    roots = [Path(".")]
    if "LOCALAPPDATA" in os.environ:
        roots.extend(sorted(Path(os.environ["LOCALAPPDATA"]).glob("GM Advisor*")))
    samples = captures([p / "captures" for p in roots], master)
    print("Blue decisions", len(samples), flush=True)
    # Skip display-only work after ranking. The planner still scores each action.
    with patch.object(ev, "skill_advice", return_value=None), patch.object(ev.planner, "outline", return_value=None):
        rows, options = replay(samples, load_config())
    if not rows:
        raise SystemExit("No usable Blue decisions")
    OUT.mkdir(parents=True, exist_ok=True)
    for name, records in (("boards", rows), ("options", options)):
        with (OUT / (name + ".csv")).open("w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=list(records[0]))
            writer.writeheader()
            writer.writerows(records)
    summary(rows)


if __name__ == "__main__":
    main()
