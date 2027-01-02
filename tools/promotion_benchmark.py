"""Replay the frozen runner benchmark and complete T1 careers with three policies."""
import argparse
import csv
import json
from concurrent.futures import ProcessPoolExecutor
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

import numpy as np

from gm.bursts import BurstHistory
from gm.state import STATS
from tools import runner_rollout as sim
from tools import rollout_report as report
from tools.rollout_capture import cohort, load_tape

OUT = Path("build/promotion")
MODES = ("logged", "stable", "experimental", "candidate")
SEEDS = range(78, 84)


def boards_for(source, runs):
    ids = json.loads((sim.OUT / "available.json").read_text())
    starts = {i: 1 if source == "opening" else sim.split(runs[i]) for i in ids}
    return {i: t for i, t in starts.items() if t and all(
        j in runs[i]["turns"] for j in range(t, 79))}


@contextmanager
def ranking_only():
    """Cache exact colour probabilities and omit display-only work in both replays."""
    with patch.object(sim.ev, "wisdom_color_probs",
                      lambda colors, mix: sim.cached_probs(tuple(colors), tuple(mix.items()))), \
            patch.object(sim.ev, "skill_advice", lambda *args: None), \
            patch.object(sim.ev.planner, "outline", lambda *args: None):
        yield


def simulate(job):
    i, r, env, start, seed, candidate = job
    tape = load_tape(i)
    modes = ("experimental",) if candidate else ("logged", "stable", "experimental")
    sim.CONFIG["pacing"]["rae"] = candidate
    results = []
    with ranking_only():
        for mode in modes:
            row, trace = sim.rollout(i, r, tape, env, mode, start, seed,
                                     verify_first=not candidate, track_history=candidate)
            if candidate:
                row["mode"] = "candidate"
            for t in sim.ANCHORS:
                if t >= start:
                    row[f"red{t}"] = int(trace[t-start][0].startswith("absorb red"))
            if start == 1:
                row["junior"] = sum(x[0].startswith("absorb") for x in trace[:24])
            results.append(row)
    return results


def check_defaults(job):
    """Replay the actual settings, comparing each finish with the frozen draw."""
    i, r, env, start, seed, expected = job
    tape = load_tape(i)
    stats = []
    with ranking_only():
        for label, mode in (("stable", "stable"), ("experimental", "stable"), ("candidate", "experimental")):
            if label == "stable" and start != 1:
                continue
            sim.CONFIG["stable_wisdom"] = label != "stable"
            checkpoints = {}
            row, _ = sim.rollout(i, r, tape, env, mode, start, seed, verify_first=False,
                                 track_history=True, checkpoints=checkpoints)
            for key, value in row.items():
                if key != "mode" and value != expected[label][key]:
                    raise ValueError(f"{label} drift in {i} T{start} seed {seed} for {key}")
            if start == 1:
                stats.append(dict(career=i, seed=seed, mode=label, **milestones(checkpoints)))
    return stats


def milestones(checkpoints):
    uses, fill, _ = checkpoints[24]
    classic = checkpoints[48][2]
    core = classic["speed"] >= 900 and classic["power"] >= 600 and classic["wit"] >= 600
    return dict(vf=int(uses + fill / 8 >= 3.5), charles=int(core),
                charles_all=int(core and classic["stamina"] + classic["guts"] >= 1000),
                **{f"pace{t}": int(n >= t // 6) for t, (n, _, _) in checkpoints.items()})


def all_anchors(row):
    return {f"{k}_all": int(all(row[f"{k}{t}"] for t in sim.ANCHORS)) for k in ("pace", "red")}


def init_defaults():
    sim.init()
    sim.CONFIG = sim.load_config()
    if not sim.CONFIG["stable_wisdom"] or not sim.CONFIG["pacing"]["rae"]:
        raise ValueError("Check with promoted config defaults")


def verify(workers):
    runs, saved = cohort()
    effects = sim.collect(runs)
    results = []
    with ProcessPoolExecutor(workers, initializer=init_defaults) as pool:
        for source in ("opening", "split"):
            ids, rows = load_results(source, runs, saved)
            envs = {i: sim.environment(effects, i) for i in ids}
            jobs = [(i, runs[i], envs[i], rows[i, seed, "stable"]["turn"], seed,
                     {m: rows[i, seed, m] for m in MODES[1:]}) for seed in SEEDS for i in ids]
            for n, data in enumerate(pool.map(check_defaults, jobs), 1):
                if source == "opening":
                    results.extend(data)
                if n % 50 == 0:
                    print("Verified", source, n, "/", len(jobs), flush=True)
    (OUT / "checks.json").write_text(json.dumps(results))


def generate(candidate, workers):
    runs, saved = cohort()
    effects = sim.collect(runs)
    OUT.mkdir(exist_ok=True, parents=True)
    with ProcessPoolExecutor(workers, initializer=sim.init) as pool:
        for source in ("opening", "split"):
            boards = boards_for(source, runs)
            print(source, len(boards), "saved", len(saved.intersection(boards)), flush=True)
            envs = {i: sim.environment(effects, i) for i in boards}
            jobs = [(i, runs[i], envs[i], start, seed, candidate)
                    for seed in SEEDS for i, start in boards.items()]
            suffix = "candidate" if candidate else "reference"
            with (OUT / f"{source}_{suffix}.jsonl").open("w", encoding="utf8") as f:
                for n, rows in enumerate(pool.map(simulate, jobs), 1):
                    for row in rows:
                        print(json.dumps(row), file=f)
                    f.flush()
                    if n % 25 == 0:
                        print(source, n, "/", len(jobs), flush=True)


def audit_history(runs):
    """Compare every pre/post board with the logged use sequence, including repeats."""
    boards = activations = extras = 0
    observed = []
    for i in boards_for("opening", runs):
        history = BurstHistory()
        count = 0
        states = load_tape(i)[1]
        checks, red = {}, {}
        for t in range(1, 79):
            if t in (1, 25, 49, 73):
                start = count
            pre, post = states[t]
            use = bool(runs[i]["turns"][t]["pop"])
            for state, expected in ((pre, count), (post, count + use)):
                if state is None:
                    continue
                history.observe(state)
                history.observe(state)
                if (state.total_bursts, state.year_start_bursts, state.bursts_lower_bound) != (
                        expected, start, False):
                    raise ValueError(f"Wisdom count mismatch in career {i} on T{t}")
            count += use
            if t in sim.ANCHORS:
                # Only T25 fill and T49 stats are needed from the next board.
                after = states[t+1][0] if t < 78 else None
                checks[t] = count, len(after.tree) if after else None, after.stats if after else None
                red[f"red{t}"] = int(runs[i]["turns"][t]["pop"] == "red")
            boards += 1
        observed.append(dict(junior=checks[24][0], pops=count, **red, **milestones(checks)))
        observed[-1].update(all_anchors(observed[-1]))
        activations += count
        extras += history.extra
    print("Verified", boards, "turns,", activations, "uses,", extras, "over cap")
    return {k: np.mean([r[k] for r in observed]) for k in observed[0]}


def load_results(source, runs, saved):
    boards = boards_for(source, runs)
    rows = {}
    for suffix in ("reference", "candidate"):
        for line in (OUT / f"{source}_{suffix}.jsonl").read_text().splitlines():
            r = json.loads(line)
            i = r["career"]
            key = i, r["seed"], r["mode"]
            if key in rows or boards.get(i) != r["turn"] or r["saved"] != (i in saved):
                raise ValueError(f"Unpaired result {key}")
            rows[key] = r
    if set(rows) != {(i, seed, m) for i in boards for seed in SEEDS for m in MODES}:
        raise ValueError("Missing or unexpected simulations")
    if source == "split":
        archive = report.read("paired")
        if set(archive) != set(boards):
            raise ValueError("Split cohort changed")
        for i, group in archive.items():
            if {x["results"][0]["seed"] for x in group} != set(SEEDS):
                raise ValueError("Seed set changed")
            for sample in group:
                for old in sample["results"]:
                    new = rows[i, old["seed"], old["mode"]]
                    if any(new[k] != v for k, v in old.items()):
                        raise ValueError(f"Reference drift for {i}, {old['seed']}, {old['mode']}")
        boards = list(archive)  # Match original resampling order as well.
    for (i, _, _), r in rows.items():
        if i not in saved:
            continue
        goals = sim.rb.vector(runs[i]["targets"])
        stats = sim.rb.vector(r)
        for stat, deficit in zip(STATS, np.maximum(goals - stats, 0)):
            r["short_" + stat] = deficit
        for surplus in (0.1, 0.5):
            r[f"target_{surplus}"] = sim.q.attainment(stats, goals, surplus)
        for weight in (0.25, 0.75):
            r[f"combined_{weight}"] = sim.q.quality(r["rank_score"], stats, goals, weight=weight)[2]
    return list(boards), rows


def summary():
    runs, saved = cohort()
    observed = audit_history(runs)
    output = []
    for source in ("split", "opening"):
        boards, rows = load_results(source, runs, saved)
        metrics = ["rank_score", "failures", "red", "pops"]
        if source == "opening":
            pending = {key for key in rows if key[2] != "logged"}
            for result in json.loads((OUT / "checks.json").read_text()):
                key = result["career"], result["seed"], result["mode"]
                pending.remove(key)
                rows[key].update(result)
                rows[key].update(all_anchors(rows[key]))
            if pending:
                raise ValueError("Incomplete checkpoint verification")
            metrics += ["junior", *(f"red{t}" for t in sim.ANCHORS)]
            metrics += ["vf", "charles", "charles_all", *(f"pace{t}" for t in sim.ANCHORS)]
            metrics += ["pace_all", "red_all"]
        quality = [*sim.q.MEASURES, *("short_" + k for k in STATS),
                   "target_0.1", "target_0.5", "combined_0.25", "combined_0.75"]
        for group, keys in (("all", metrics), ("saved", quality)):
            ids = [i for i in boards if group == "all" or i in saved]
            for k in keys:
                values = {m: np.array([[rows[i, seed, m][k] for seed in SEEDS] for i in ids])
                          for m in MODES if m != "logged" or k in sim.q.MEASURES}
                mae = None
                if k in sim.q.MEASURES:
                    actual = [sim.q.finish(runs[i])[sim.q.MEASURES.index(k)] for i in ids]
                    mae = np.abs(values["logged"].mean(axis=1) - actual).mean()
                for a, b in (("stable", "experimental"), ("experimental", "candidate"),
                             ("stable", "candidate")):
                    gaps = values[b] - values[a]
                    lo, hi = report.crossed_interval(gaps)
                    by_run = gaps.mean(axis=1)
                    output.append(dict(source=source, sample=group, metric=k, careers=len(ids),
                                       baseline=a, policy=b, base_mean=values[a].mean(),
                                       mean=values[b].mean(), delta=gaps.mean(), low=lo, high=hi,
                                       higher=int(sum(by_run > 0)), equal=int(sum(by_run == 0)),
                                       logged_mae=mae,
                                       recorded=observed.get(k) if source == "opening" else None))
    with Path("docs/promotion_benchmark.csv").open("w", newline="", encoding="utf8") as f:
        writer = csv.DictWriter(f, fieldnames=output[0], lineterminator="\n")
        writer.writeheader()
        writer.writerows(output)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--candidate", action="store_true")
    parser.add_argument("--summary", action="store_true")
    parser.add_argument("--verify", action="store_true")
    parser.add_argument("--workers", type=int, default=6)
    args = parser.parse_args()
    if args.verify:
        verify(args.workers)
    elif args.summary:
        summary()
    else:
        generate(args.candidate, args.workers)
