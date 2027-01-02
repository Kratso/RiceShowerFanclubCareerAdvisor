"""Evaluate finish proxies on recorded outcomes and the paired Blue benchmark."""
import json
from collections import Counter
from itertools import combinations
from statistics import mean, median

import numpy as np

from gm.state import STATS
from tools import runner_benchmark as rb

CHECKPOINTS = (25, 49, 73, 78)
MEASURES = ("rank_score", "target", "combined")


def attainment(stats, goals, surplus=0.25):
    """100 at the requested line. Every additional stat is worth something."""
    if np.any(goals <= 0):
        raise ValueError("An explicit positive target is required for every stat")
    diff = stats - goals
    return 100 * (1 + (np.minimum(0, diff).sum() + surplus * np.maximum(0, diff).sum()) / goals.sum())


def quality(rank, stats, goals, surplus=0.25, weight=0.5):
    target = attainment(stats, goals, surplus)
    # One unit per 1,000 rank points or three target points. The origin cancels in comparisons.
    combined = weight * (rank - 23000) / 1000 + (1 - weight) * (target - 100) / 3
    return np.array([rank, target, combined])


def finish(r, **kwargs):
    f = r["finish"]
    return quality(f["rating"], rb.vector(f["stats"]), rb.vector(r["targets"]), **kwargs)


def saved_rows():
    rows = json.loads((rb.OUT / "saved.json").read_text(encoding="utf-8"))
    for r in rows:
        if "turns" in r:
            r["turns"] = {int(t): x for t, x in r["turns"].items()}
    return rows


def order(a, b):
    """Concordance for non-tied outcomes. A tied prediction gets half credit."""
    observed = np.sign(a[:, None] - a)
    predicted = np.sign(b[:, None] - b)
    keep = np.triu(observed != 0, 1)
    return np.mean((1 + (observed * predicted)[keep]) / 2)


def endpoints(rows):
    results = []
    for n, r in enumerate(rows, 1):
        gap = rb.vector(r["finish"]["stats"]) - rb.vector(r["targets"])
        results.append(dict(row=n, career=r["career"], build=r["build"], skills=r["finish"]["skills"],
                            misses=-np.minimum(gap, 0).sum(), excess=np.maximum(gap, 0).sum(),
                            **dict(zip(MEASURES, finish(r))), **dict(zip(STATS, gap)),
                            **{"goal_" + k: r["targets"][k] for k in STATS},
                            **{"final_" + k: r["finish"]["stats"][k] for k in STATS}))
    rb.write("quality_endpoints", results)
    a = np.array([finish(r) for r in rows])
    print("Endpoint n, mean, SD", len(a), a.mean(axis=0).round(2), a.std(axis=0).round(2))
    print("Rank/target corr", round(np.corrcoef(a.T)[0, 1], 3))
    for credit in (0, 0.1, 0.25, 0.5, 1):
        b = np.array([finish(r, surplus=credit) for r in rows])
        print("Surplus, median target, target vs rank and default", credit, round(median(b[:, 1]), 2),
              round(order(a[:, 0], b[:, 1]), 3), round(order(a[:, 1], b[:, 1]), 3))
    for w in (0.25, 0.5, 0.75):
        c = np.array([finish(r, weight=w)[2] for r in rows])
        print("Rank share, composite vs rank, target", w, round(order(a[:, 0], c), 3),
              round(order(a[:, 1], c), 3))
    print("Identical target rows", [(i+1, j+1) for i, j in combinations(range(len(rows)), 2)
                                     if rows[i]["targets"] == rows[j]["targets"]])


def forecast(r, t, remaining, surplus=0.25, weight=0.5):
    x = r["turns"][t]
    stats = np.minimum(rb.vector(r["caps"]), rb.vector(x["stats"]) + remaining[3:])
    return quality(rb.balance(x) + remaining[2], stats, rb.vector(r["targets"]), surplus, weight)

def validate(runs, saved):
    scores, forecasts = [], []
    full = {i: r for i, r in runs.items() if "finish" in r and 78 in r["turns"]}
    for t in CHECKPOINTS:
        # Learn remaining progress from all other T78 finishes. The source of a target
        # never enters the remaining-gains calculation.
        delta = {i: np.r_[0, 0, r["finish"]["rating"] - rb.balance(r["turns"][t]),
                           rb.vector(r["finish"]["stats"]) - rb.vector(r["turns"][t]["stats"])]
                 for i, r in full.items() if t in r["turns"]}

        def remaining(*omit):
            return np.median([d for i, d in delta.items() if i not in omit], axis=0)

        for sample, cohort in (("all", full), ("saved", saved)):
            ids = [i for i in cohort if i in delta]
            truth = {i: finish(cohort[i]) for i in ids}
            predictions = {i: forecast(cohort[i], t, remaining(i)) for i in ids}
            baseline = {i: np.median([truth[j] for j in ids if j != i], axis=0) for i in ids}
            error = np.abs([predictions[i] - truth[i] for i in ids])
            naive = np.abs([baseline[i] - truth[i] for i in ids])
            outcomes = []
            for i, j in combinations(ids, 2):
                progress = remaining(i, j)
                predicted = forecast(cohort[i], t, progress) - forecast(cohort[j], t, progress)
                observed = truth[i] - truth[j]
                outcomes.append(np.where(observed == 0, np.nan, (1 + np.sign(predicted * observed)) / 2))
            for n, metric in enumerate(MEASURES if sample == "saved" else MEASURES[:1]):
                scores.append(dict(sample=sample, turn=t, metric=metric, n=len(ids),
                                   mae=error[:, n].mean(), naive=naive[:, n].mean(),
                                   order=np.nanmean(np.array(outcomes)[:, n])))
                for i in ids:
                    forecasts.append(dict(sample=sample, turn=t, career=i, metric=metric,
                                          actual=truth[i][n], predicted=predictions[i][n], base=baseline[i][n]))
    rb.write("quality_forecasts", forecasts)
    rb.write("quality_validation", scores)
    for x in scores:
        print(x["sample"], x["turn"], x["metric"], x["n"], *[round(x[k], 3) for k in ("mae", "naive", "order")])

def forward(runs, saved):
    """Freeze progress curves at the midpoint of the saved-target careers."""
    cutoff = sorted(saved)[len(saved) // 2]
    reference = rb.continuations(r for i, r in runs.items() if i < cutoff)
    test = [r for i, r in saved.items() if i >= cutoff]
    scores = []
    for t in CHECKPOINTS:
        rows = [r for r in test if t in r["turns"]]
        truth = np.array([finish(r) for r in rows])
        predicted = np.array([forecast(r, t, reference[t]) for r in rows])
        for n, metric in enumerate(MEASURES):
            scores.append(dict(turn=t, metric=metric, n=len(rows), mae=abs(truth[:, n] - predicted[:, n]).mean(),
                               order=order(truth[:, n], predicted[:, n])))
    rb.write("quality_forward", scores)


def blue_score(r, b, d, remaining, surplus=0.25, weight=0.5):
    """Transport only a modelled change from the same refreshed board."""
    projected = rb.vector(b["stats"]) + d[:5] + remaining[3:]
    rank = rb.balance(b) + d[5] + 2 * d[6] + remaining[2]
    return quality(rank, np.minimum(rb.vector(r["caps"]), projected), rb.vector(r["targets"]), surplus, weight)


def blue(runs, saved):
    # All careers with an explicit target are held out of both fits at once.
    training = {i: r for i, r in runs.items() if i not in saved}
    hist = rb.continuations(training.values())
    result, pairs = [], []
    for h in (1, 3, 5):
        steps, _ = rb.samples(training, h)
        a, b = map(np.array, zip(*[(x, y) for _, _, x, y in steps]))
        fit = rb.ridge(a, b, 0.05 * len(a))
        control = rb.ridge(a[:, rb.ACTION_COLUMNS:], b, 0.05 * len(a))
        factual, disputed = rb.samples(saved, h)
        for i, t, x, _ in factual:
            r = saved[i]
            board = r["turns"][t]["post"]
            for method, d in (("chosen", fit(x)), ("board", control(x[rb.ACTION_COLUMNS:]))):
                q = blue_score(r, board, d, hist[t + h])
                result.append(dict(horizon=h, career=i, turn=t, method=method,
                                   **dict(zip(MEASURES, abs(q - finish(r))))))
        for i, t, r, board in disputed:
            if t + h not in hist:
                continue
            ds, de = [fit(rb.blue_features(t, board, board[m])) for m in rb.MODES]

            def difference(**kwargs):
                return (blue_score(r, board, de, hist[t + h], **kwargs) -
                        blue_score(r, board, ds, hist[t + h], **kwargs))

            pairs.append(dict(horizon=h, career=i, turn=t, stable=board["stable"],
                              experimental=board["experimental"], energy=de[8] - ds[8],
                              **dict(zip(MEASURES, difference())),
                              target10=difference(surplus=0.1)[1], target50=difference(surplus=0.5)[1],
                              rank25=difference(weight=0.25)[2], rank75=difference(weight=0.75)[2]))
        print("Horizon", h, "training", len(steps), "test", len(factual))
        for method in ("chosen", "board"):
            z = [row for row in result if row["horizon"] == h and row["method"] == method]
            print(method, *[round(mean(row[k] for row in z), 4) for k in MEASURES])
        subset = [row for row in pairs if row["horizon"] == h]
        print("Paired", len(subset), len({row["career"] for row in subset}))
        for k in (*MEASURES, "energy", "target10", "target50", "rank25", "rank75"):
            print(k, round(mean(row[k] for row in subset), 4), sum(row[k] > 0 for row in subset))
    rb.write("quality_blue", pairs)
    rb.write("quality_blue_errors", result)


def main():
    runs, rows = rb.load(), saved_rows()
    saved = {r["career"]: r for r in rows if r["career"] is not None}
    for i, r in saved.items():
        if r["finish"] != runs[i]["finish"] or r["card"] != runs[i]["card"]:
            raise ValueError("Rebuild saved targets and replay from the same captures")
    print("New goals", sum(r["targets"] != runs[i]["targets"] for i, r in saved.items()))
    print("Replayed", Counter(rb.classify(x) for r in saved.values() for x in r["turns"].values()))
    endpoints(rows)
    validate(runs, saved)
    forward(runs, saved)
    blue(runs, saved)


if __name__ == "__main__":
    main()
