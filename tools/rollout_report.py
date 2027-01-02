"""Audit paired simulations with equal weight per career, including validation controls."""
import csv
import json
from collections import defaultdict
from statistics import mean, median
from copy import copy

import numpy as np

from gm.state import STATS
from tools import runner_rollout as sim
from tools import runner_quality as q
from tools.rollout_capture import OUT, load_tape

MEASURES = q.MEASURES
KEYS = (*MEASURES, *STATS, "recoveries", "pops", "red", "trains", "failures", "synthetic")


def write(name, rows):
    with (OUT / (name + ".csv")).open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=rows[0])
        writer.writeheader()
        writer.writerows(rows)


def read(tag):
    data = defaultdict(list)
    with (OUT / (tag + ".jsonl")).open(encoding="utf-8") as f:
        for line in f:
            sample = json.loads(line)
            log, a, b = sample["results"]
            if (log["mode"], a["mode"], b["mode"]) != ("logged", "stable", "experimental"):
                raise ValueError("Unexpected branch order")
            if len({(r["career"], r["turn"], r["seed"]) for r in sample["results"]}) != 1:
                raise ValueError("Unpaired draws")
            if any(len(z) != 79 - a["turn"] for z in sample["logs"]):
                raise ValueError("Incomplete trajectory")
            data[a["career"]].append(sample)
    seeds = [{x["results"][0]["seed"] for x in group} for group in data.values()]
    if not seeds or any(s != seeds[0] or len(s) != len(group) for s, group in zip(seeds, data.values())):
        raise ValueError("Expected the same seeds for every career")
    return data


def aggregate(data, runs):
    rows = []
    for i, group in data.items():
        r = runs[i]
        start = sim.split(r)
        first = group[0]["results"]
        row = dict(career=i, split=start, reason=first[0]["group"], saved=first[0]["saved"],
                   draws=len(group), stable=first[1]["first"], experimental=first[2]["first"])
        for j, name in enumerate(("logged", "stable", "experimental")):
            for k in KEYS:
                row[name + "_" + k] = mean(x["results"][j][k] for x in group)
        for k in KEYS:
            row["delta_" + k] = row["experimental_" + k] - row["stable_" + k]
        row["rank_wins"] = sum(x["results"][2]["rank_score"] > x["results"][1]["rank_score"] for x in group)
        row["changed_clicks"] = mean(sum(u[0] != v[0] for u, v in zip(x["logs"][1], x["logs"][2])) for x in group)
        row["energy_mae"] = mean(abs(x["logs"][0][t-start][1] - r["turns"][t+1]["energy"])
                                 for x in group for t in range(start, 78)) if start < 78 else 0
        row["player_risk"] = sum(x.get("post", x)["trains"].get(x["action"], {}).get("fail", 0)
                                 for t, x in r["turns"].items() if t >= start)
        for k, v in zip(MEASURES, q.finish(r)):
            row["true_" + k] = v
            if k != "rank_score" and not row["saved"]:
                for key in ("true", "logged", "stable", "experimental", "delta"):
                    row[key + "_" + k] = None
        rows.append(row)
    return rows


def uncertainty(groups, metric, draws=5000):
    """Crossed bootstrap. Resample whole careers and shared seed columns independently."""
    gaps = np.array([[x["results"][2][metric] - x["results"][1][metric] for x in group]
                     for group in groups])
    return crossed_interval(gaps, draws)


def crossed_interval(gaps, draws=5000):
    """Resample careers and shared seed columns independently."""
    n, m = gaps.shape
    rng = np.random.default_rng(42)
    careers = rng.integers(n, size=(draws, n, 1))
    repeats = rng.integers(m, size=(draws, 1, m))
    return np.percentile(gaps[careers, repeats].mean(axis=(1, 2)), [2.5, 97.5])


def summarize(rows, data):
    groups = {"all": rows, "saved": [r for r in rows if r["saved"]]}
    groups.update({reason: [r for r in rows if r["reason"] == reason]
                   for reason in ("recovery", "blue", "timing")})
    groups.update(early=[r for r in rows if r["split"] < 49], late=[r for r in rows if r["split"] >= 49])
    out = []
    for name, cohort in groups.items():
        if not cohort:
            continue
        for k in MEASURES if name == "saved" else MEASURES[:1]:
            delta = [r["delta_" + k] for r in cohort]
            lo, hi = uncertainty([data[r["career"]] for r in cohort], k)
            record = dict(sample=name, metric=k, careers=len(cohort),
                          stable=mean(r["stable_" + k] for r in cohort),
                          experimental=mean(r["experimental_" + k] for r in cohort),
                          gap=mean(delta), median=median(delta), wins=sum(v > 0 for v in delta),
                          low=lo, high=hi,
                          bias=mean(r["logged_" + k] - r["true_" + k] for r in cohort),
                          mae=mean(abs(r["logged_" + k] - r["true_" + k]) for r in cohort))
            out.append(record)
            print(name, k, *(round(v, 3) for v in list(record.values())[2:]))
    for k in ("recoveries", "pops", "red", "failures", "synthetic"):
        print(k, *[round(mean(r[m + "_" + k] for r in rows), 2) for m in ("logged", "stable", "experimental")])
    print("Mean energy MAE, player expected failures, changed clicks",
          *[round(mean(r[k] for r in rows), 2) for k in ("energy_mae", "player_risk", "changed_clicks")])
    print("Per-seed mean differences", [round(mean(v[j]["results"][2]["rank_score"] -
          v[j]["results"][1]["rank_score"] for v in data.values())) for j in range(rows[0]["draws"])])
    return out

def reset_control(rows, data, runs):
    """Diagnose error with exact recorded boards before each action, including activations."""
    effects = sim.collect(runs)
    for row in rows:
        i = row["career"]
        r, start = runs[i], row["split"]
        tape = load_tape(i)[1]
        env = sim.environment(effects, i)
        scores = []
        for sample in data[i]:
            seed = sample["results"][0]["seed"]
            at = r["turns"][start]
            stats = dict(at["stats"])
            bank = sim.gross(at)
            for t in range(start, 79):
                pre, post = tape[t]
                s = copy(post or pre)
                x = r["turns"][t]
                c = next(c for c in s.commands if c.id == x["action"])
                old, sp = s.stats, s.skill_pts
                sim.advance(s, c, sim.BLUE, env, seed, 0)
                for k in STATS:
                    stats[k] = min(r["caps"][k], stats[k] + s.stats[k] - old[k])
                bank += s.skill_pts - sp
            scores.append(sim.stat_score(stats) + 2 * bank)
        row["reset_rank"] = mean(scores)
        row["reset_error"] = row["reset_rank"] - row["true_rank_score"]
    for label, sub in (("all", rows), ("early", [r for r in rows if r["split"] < 49]),
                       ("late", [r for r in rows if r["split"] >= 49])):
        print("Reset", label, "bias, MAE", round(mean(r["reset_error"] for r in sub)),
              round(mean(abs(r["reset_error"]) for r in sub)))


def sensitivity(data, other):
    primary, alt = [], []
    for i, samples in other.items():
        by_seed = {x["results"][0]["seed"]: x for x in data[i]}
        for sample in samples:
            for src, out in ((sample, alt), (by_seed[sample["results"][0]["seed"]], primary)):
                _, a, b = src["results"]
                out.append(b["rank_score"] - a["rank_score"])
    print("Paired sensitivity n, standard, no discounts", len(primary), round(mean(primary)), round(mean(alt)))


def main():
    sim.init()
    runs, _ = sim.cohort()
    data = read("paired")
    rows = aggregate(data, runs)
    print("Draws per career", rows[0]["draws"], "turns per draw", sum(79-r["split"] for r in rows))
    summary = summarize(rows, data)
    reset_control(rows, data, runs)
    if (OUT / "nodiscount.jsonl").exists():
        sensitivity(data, read("nodiscount"))
    write("careers", rows)
    write("summary", summary)
    details = []
    for samples in data.values():
        for sample in samples:
            for branch in sample["results"]:
                if not branch["saved"]:
                    branch["combined"] = branch["target"] = None
                details.append(branch)
    write("draws", details)


if __name__ == "__main__":
    main()
