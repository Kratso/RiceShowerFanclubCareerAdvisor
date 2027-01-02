"""Cross-career benchmarks. Outputs stay local and neither advisor is modified."""
import csv
import json
import random
from collections import Counter, defaultdict
from statistics import mean, median

import numpy as np

from gm.rating import stat_points
from gm.state import STATS
from tools.runner_capture import OUT

MODES = ("stable", "experimental")


def load():
    with (OUT / "runs.jsonl").open(encoding="utf-8") as file:
        runs = dict(enumerate(map(json.loads, file), 1))
    for r in runs.values():
        r["turns"] = {int(t): x for t, x in r["turns"].items()}
    return runs


def pick(x, mode):
    """Use the refreshed recommendation only when that activation was recorded."""
    label = x[mode]
    if label and label.startswith("absorb") and "post" in x:
        action = x["post"][mode]
        return label.split(" + ")[0] + " + " + action if action else None
    return label


def classify(x):
    a, b = (pick(x, m) for m in MODES)
    if not a or not b:
        return "missing"
    if a.startswith("absorb") != b.startswith("absorb"):
        return "timing"
    if a.startswith("absorb") and "post" not in x:
        return "unobserved refresh"
    if a == b:
        return "same"
    actions = [l.split(" + ")[-1] for l in (a, b)]
    if all(action in STATS for action in actions):
        return x["pop"] if a.startswith("absorb") else "ordinary training"
    if any(action.startswith("race") for action in actions):
        return "race"
    return "recovery"


def deficit(stats, targets):
    return sum(max(0, targets[k] - stats[k]) for k in STATS)


def write(name, rows):
    if rows:
        with (OUT / (name + ".csv")).open("w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=rows[0])
            writer.writeheader()
            writer.writerows(rows)


def audit(runs):
    rows, careers = [], []
    for i, r in runs.items():
        days, finish = r["turns"], r.get("finish")
        full = all(t in days for t in range(1, 79))
        count = Counter()
        for t, x in days.items():
            group = classify(x)
            count[group] += 1
            rows.append(dict(career=i, turn=t, group=group, ready=x["ready"], pop=x["pop"],
                             stable=pick(x, "stable"), experimental=pick(x, "experimental"),
                             player=x["player"], linked=bool(finish), full=full))
        careers.append(dict(career=i, build=r["build"], turns=len(days), full=full, last=max(days),
                            rating=finish["rating"] if finish else None,
                            shortfall=deficit(finish["stats"], r["targets"]) if finish else None,
                            skills=finish["skills"] if finish else None, same=count["same"],
                            unresolved=count["missing"] + count["unobserved refresh"]))
    write("careers", careers)
    write("decisions", rows)
    print("Careers, decisions", len(careers), len(rows))
    print("All, T78, complete by finish", Counter((bool(c["rating"]), c["last"] == 78, c["full"]) for c in careers))
    print("Live decisions", Counter(r["group"] for r in rows))
    return careers


def vector(stats):
    return np.array([stats[k] for k in STATS], dtype=float)


def balance(x, rate=2):
    # A proxy for unspent SP, separate from the game's actual finish score.
    return x["rating"] + rate * x["sp"]


def continuations(runs):
    """Estimate remaining progress from other recorded careers by exact turn."""
    by_turn = defaultdict(list)
    for r in runs:
        if "finish" not in r or 78 not in r["turns"]:
            continue
        end = r["finish"]
        for t, x in r["turns"].items():
            by_turn[t].append([end["rating"], deficit(end["stats"], r["targets"]),
                               end["rating"] - balance(x), *(vector(end["stats"]) - vector(x["stats"]))])
    return {t: np.median(rows, axis=0) for t, rows in by_turn.items()}


def projected_gap(r, stats, remaining):
    return np.maximum(0, vector(r["targets"]) - stats - remaining).sum()


def validate_finish(r, i, history):
    if "finish" not in r or 78 not in r["turns"]:
        return
    f = r["finish"]
    gap = deficit(f["stats"], r["targets"])
    for t, x in r["turns"].items():
        if t not in history:
            continue
        row = history[t]
        yield dict(career=i, turn=t, actual=f["rating"], baseline=row[0], predicted=balance(x) + row[2],
                   gap=gap, base_gap=row[1], predicted_gap=projected_gap(r, vector(x["stats"]), row[3:]))


def step_outcome(before, after):
    return np.array([*(vector(after["stats"]) - vector(before["stats"])),
                     after["rating"] - before["rating"], after["sp"] - before["sp"],
                     after["tips"] - before["tips"], after["energy"] - before["energy"]])


# First 11 columns describe the action. The rest are identical for every option.
ACTION_COLUMNS = 11


def blue_features(t, board, action):
    """Server preview on the activated board, before the training response."""
    c = board["trains"][action]
    ok = 1 - c["fail"]
    gains = [c["g"].get(k, 0) * ok for k in STATS]
    offers = list(board["trains"].values())
    return np.array([*gains, c["sp"] * ok, c["en"], c["fail"], c["heads"] * ok, c["group"] * ok,
                     action == "wit", t, board["energy"], board["bonds"], board["tips"],
                     *vector(board["stats"]), board["sp"], board["mood"], board["levels"],
                     max(sum(c["g"].values()) for c in offers), max(c["heads"] for c in offers),
                     max(c["sp"] for c in offers), any(c["group"] for c in offers)])


def ridge(x, y, penalty):
    """Multi-output linear ridge, standardization fitted only on the training data."""
    mu, base, scale = x.mean(axis=0), y.mean(axis=0), x.std(axis=0)
    scale[scale < 1e-8] = 1
    z = (x - mu) / scale
    w = np.linalg.solve(z.T @ z + penalty * np.eye(z.shape[1]), z.T @ (y - base))
    return lambda v: base + ((v - mu) / scale) @ w


def samples(runs, horizon=1):
    steps, pairs = [], []
    for i, r in runs.items():
        days = r["turns"]
        for t, x in days.items():
            if x["pop"] != "blue" or "post" not in x:
                continue
            board = x["post"]
            if all(t + j in days for j in range(1, horizon + 1)) and x["action"] in board["trains"]:
                y = step_outcome(board, days[t + horizon])
                steps.append((i, t, blue_features(t, board, x["action"]), y))
            if classify(x) == "blue" and all(board[m] in board["trains"] for m in MODES):
                pairs.append((i, t, r, board))
    return steps, pairs


def folds(runs, n=5):
    """A career and all of its boards, including both models, belong to a single fold."""
    ids = list(runs)
    random.Random(78).shuffle(ids)
    for j in range(n):
        yield set(ids[j::n])


def evaluate(runs, splits, horizon=1, strength=0.05):
    steps, pairs = samples(runs, horizon)
    checks, predictions, paired = [], [], []
    for train, test in splits:
        assert not train & test
        history = continuations(runs[i] for i in sorted(train))
        for i in sorted(test):
            checks.extend(validate_finish(runs[i], i, history))
        a, b = map(np.array, zip(*[(x, y) for i, t, x, y in steps if i in train]))
        step = ridge(a, b, strength * len(a))
        state_only = ridge(a[:, ACTION_COLUMNS:], b, strength * len(a))
        for i, t, x, y in steps:
            if i in test:
                predictions.append((i, t, y, step(x), state_only(x[ACTION_COLUMNS:])))
        for i, t, r, board in pairs:
            if i not in test or t + horizon not in history:
                continue
            stable, experimental = (board[m] for m in MODES)
            ds, de = [step(blue_features(t, board, k)) for k in (stable, experimental)]
            remaining = history[t + horizon][3:]
            gs, ge = [projected_gap(r, vector(board["stats"]) + d[:5], remaining) for d in (ds, de)]
            change = de - ds
            paired.append(dict(career=i, turn=t, horizon=horizon, stable=stable, experimental=experimental,
                               observed=all(t + j in r["turns"] for j in range(1, horizon + 1)),
                               linked="finish" in r, rating_proxy=change[5] + 2 * change[6],
                               shortfall=ge - gs, stats=sum(change[:5]), rating_now=change[5],
                               sp=change[6], tips=change[7], energy=change[8]))
    return checks, predictions, paired

def bootstrap(runs, splits, horizon, draws=1000):
    """Refit the proxy on resampled careers. Never move a replicate across folds."""
    steps, pairs = samples(runs, horizon)
    ids, a, y = zip(*[(i, x, d[5] + 2 * d[6]) for i, t, x, d in steps])
    ids, a, y = map(np.array, (ids, a, y))
    diff = [(i, blue_features(t, board, board["experimental"]) - blue_features(t, board, board["stable"]))
            for i, t, _, board in pairs if t + horizon <= 78]
    pids, dx = map(np.array, zip(*diff))
    rng = np.random.default_rng(78)
    estimates = np.zeros((draws, 2))
    keys = list(runs)
    for k in range(draws):
        copies = Counter(rng.choice(keys, size=len(keys)))
        for train, test in splits:
            indices = np.repeat(np.arange(len(ids)), [copies[i] if i in train else 0 for i in ids])
            weights = np.array([copies[i] if i in test else 0 for i in pids])
            predict = ridge(a[indices], y[indices], 0.05 * len(indices))
            estimates[k] += [weights @ (predict(dx) - predict(0)), weights.sum()]
    return np.percentile(estimates[:, 0] / estimates[:, 1], [2.5, 97.5])


def errors(rows):
    actual, forecast, baseline = map(np.array, zip(*(p[2:] for p in rows)))
    return [np.abs(delta[:, 5] + 2 * delta[:, 6]).mean()
            for delta in (actual - forecast, actual - baseline)]


def summarize(runs, splits, name, horizons=(1, 3, 5)):
    all_pairs, summary = [], []
    for h in horizons:
        checks, pred, pairs = evaluate(runs, splits, h)
        all_pairs.extend(pairs)
        if h == 1:
            write(name + "_forecasts", checks)
            for lo, hi in ((1, 24), (25, 48), (49, 72), (73, 78), (78, 78)):
                sub = [x for x in checks if lo <= x["turn"] <= hi]
                print(name, lo, hi, "MAE rating/base and gap/base",
                      *[round(mean(abs(x[k] - x[j]) for x in sub), 1)
                        for k, j in (("actual", "predicted"), ("actual", "baseline"),
                                     ("gap", "predicted_gap"), ("gap", "base_gap"))])
        disputed = [p for p in pred if classify(runs[p[0]]["turns"][p[1]]) == "blue"]
        low, high = bootstrap(runs, splits, h)
        record = dict(horizon=h, test_outcomes=len(pred), test_disputes=len(disputed),
                      pairs=len(pairs), careers=len({x["career"] for x in pairs}),
                      linked=sum(x["linked"] for x in pairs), **{k: mean(x[k] for x in pairs) for k in
                      ("rating_proxy", "rating_now", "shortfall", "stats", "sp", "tips", "energy")},
                      low=low, high=high, mae=errors(pred)[0], baseline=errors(pred)[1],
                      dispute_mae=errors(disputed)[0], dispute_base=errors(disputed)[1])
        summary.append(record)
        print(name, " ".join(f"{k}={v:.2f}" for k, v in record.items()), flush=True)
    write(name + "_pairs", all_pairs)
    write(name + "_summary", summary)


def sensitivity(runs, splits):
    steps, pairs = samples(runs)
    def preview(board, mode):
        c = board["trains"][board[mode]]
        ok = 1 - c["fail"]
        return np.array([sum(c["g"].values()) * ok, c["sp"] * ok, c["en"],
                         c["fail"], c["heads"], c["group"]])
    print("Paired previews, stats SP energy risk heads group", np.round(np.mean([
        preview(b, "experimental") - preview(b, "stable") for _, _, _, b in pairs], axis=0), 3))
    # Identify likely intervening purchases via large changes in held skill value.
    def changed(i, t, x, y):
        b = runs[i]["turns"][t]["post"]
        after = runs[i]["turns"][t + 1]
        return abs(y[5] - sum(stat_points(after["stats"][k]) - stat_points(b["stats"][k]) for k in STATS)) > 50
    clean = [z for z in steps if not changed(*z)]
    for subset in (steps, clean):
        swings, actual, forecast, baseline = [], [], [], []
        for train, test in splits:
            a, b = map(np.array, zip(*[(x, y) for i, t, x, y in subset if i in train]))
            fit = ridge(a, b, 0.05 * len(a))
            controls = ridge(a[:, ACTION_COLUMNS:], b, 0.05 * len(a))
            for i, t, x, y in subset:
                if i in test:
                    actual.append(y)
                    forecast.append(fit(x))
                    baseline.append(controls(x[ACTION_COLUMNS:]))
            for i, t, r, board in pairs:
                if i in test:
                    s, e = (fit(blue_features(t, board, board[m])) for m in MODES)
                    swings.append(e - s)
        print(len(subset), "rate, gap, MAE, baseline MAE")
        for rate in (0, 1, 2, 3):
            def metric(seq):
                return np.array([d[5] + rate * d[6] for d in seq])
            print(rate, round(metric(swings).mean(), 1),
                  *[round(np.abs(metric(actual) - metric(seq)).mean(), 1) for seq in (forecast, baseline)])


def main():
    runs = load()
    audit(runs)
    finished = [r for r in runs.values() if "finish" in r and 78 in r["turns"]]
    groups = defaultdict(list)
    for r in finished:
        groups[r["card"], tuple(r["deck"]), r["build"]].append(r["finish"]["rating"])
    print("Cohort size counts", Counter(map(len, groups.values())))
    print("Within-setup rating ranges", sorted(max(v) - min(v) for v in groups.values() if len(v) > 1))
    for mode in MODES:
        misses = [sum(pick(x, mode) != x["player"] for x in r["turns"].values())
                  for r in finished if len(r["turns"]) == 78]
        print(mode, "fewest deviations in complete career", min(misses))
    ratios = []
    for r in finished:
        last, end = r["turns"][78], r["finish"]
        gain = end["rating"] - last["rating"] - sum(stat_points(end["stats"][k]) -
                                                    stat_points(last["stats"][k]) for k in STATS)
        if last["sp"] > 0:
            ratios.append(gain / last["sp"])
    print("T78 skill component increase / SP available, median", round(median(ratios), 3))
    splits = [(runs.keys() - test, test) for test in folds(runs)]
    sensitivity(runs, splits)
    summarize(runs, splits, "crossfit")
    first = set(list(runs)[:len(runs) * 2 // 3])
    summarize(runs, [(first, runs.keys() - first)], "later")


if __name__ == "__main__":
    main()
