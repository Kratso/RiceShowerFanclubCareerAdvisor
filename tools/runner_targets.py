"""Re-score the subset with explicit per-career targets. Keep endpoint-only reports separate."""
import json
import os
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

from gm import runlog
from gm.parse import default_master
from gm.state import STATS
from tools.runner_capture import OUT, capture, replay


class Saved:
    def __init__(self, key, entry):
        self.key = key
        self.entry = entry

    def run(self, key):
        if key != self.key:
            raise ValueError("Wrong saved career")
        return self.entry


def explicit(entry):
    stats = entry.get("stats") or {}
    return all(isinstance(stats.get(s), int) and stats[s] > 0 for s in STATS)


def read(path):
    return json.loads(path.read_text(encoding="utf-8-sig")) if path.is_file() else {}


def fingerprint(card, rating, stats):
    return card, rating, tuple(stats[k] for k in STATS)


def task(item):
    key, entry, run, f = item
    if not run:
        return dict(build=entry.get("build"), card=f["card_id"], targets=entry["stats"],
                    finish=dict(stats=f["stats"], rating=f["rank_score"], skills=len(f["skills"])))
    first = run[min(run)][0].state
    if entry.get("start_time") and first.start_time and entry["start_time"] != first.start_time:
        raise ValueError("Saved goal start does not match the capture")
    return replay((run, f), Saved(key, entry))


def main():
    master = default_master()
    if not master.available:
        raise RuntimeError("Need local game database")
    roots = [Path(".")]
    if "LOCALAPPDATA" in os.environ:
        roots.extend(sorted(Path(os.environ["LOCALAPPDATA"]).glob("GM Advisor*")))
    entries, finals, runs = {}, {}, defaultdict(dict)
    for root in roots:
        for key, entry in read(root / "runs/targets.json").get("runs", {}).items():
            if explicit(entry):
                if key in entries and entries[key]["stats"] != entry["stats"]:
                    raise ValueError("Conflicting targets for the same career")
                entries[key] = entry
    for root in roots:
        for file in (root / "runs/feedback").glob("*.json"):
            report = read(file)
            key, f = str(report.get("run_id")), report.get("final")
            if key in entries and f and f.get("rank_score") and report["turns"][-1] == 78:
                if f.get("name") and entries[key].get("chara_name") not in (None, "", f["name"]):
                    raise ValueError("Wrong trainee")
                finals[key] = f
        files = runlog.CaptureFiles(root / "captures")
        index = read(root / "runs/capture-index.json")
        if index:
            starts = {t: k for k, item in index.items() for t in item["starts"]}
            names = files.by_run(starts, set(entries))
            files = [files.folder / name for name in sorted(n for group in names.values() for n in group)]
        print(root.name, len(files), "files", flush=True)
        capture(files, master, finals, runs)

    matched = {}
    with (OUT / "runs.jsonl").open(encoding="utf-8") as file:
        for i, line in enumerate(file, 1):
            r = json.loads(line)
            if (f := r.get("finish")) and "78" in r["turns"]:
                fp = fingerprint(r["card"], f["rating"], f["stats"])
                if fp in matched:
                    raise ValueError("Ambiguous replay join")
                matched[fp] = (i, r)
    items, ids = [], []
    for k, entry in entries.items():
        f = finals.get(k)
        if not f:
            continue
        fp = fingerprint(f["card_id"], f["rank_score"], f["stats"])
        if fp in matched:
            i, previous = matched[fp]
            if set(map(int, previous["turns"])) != set(runs[k]):
                raise ValueError(f"Different capture set for career {i}")
            ids.append(i)
            items.append((k, entry, runs[k], f))
        elif not runs.get(k):
            ids.append(None)
            items.append((k, entry, None, f))
    print("Explicit, linked, replayable", len(entries), len(items), sum(bool(i) for i in ids), flush=True)
    with ProcessPoolExecutor(4) as pool:
        out = [dict(r, career=i) for i, r in zip(ids, pool.map(task, items))]
    (OUT / "saved.json").write_text(json.dumps(out), encoding="utf-8")


if __name__ == "__main__":
    main()
