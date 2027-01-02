"""Cache anonymized GM decision states for counterfactual continuation experiments."""
import json
import os
import pickle
from collections import defaultdict
from pathlib import Path

from gm import master as master_data, mechanics, state
from gm.parse import default_master
from gm.runlog import CaptureFiles
from tools import runner_capture, runner_quality as q
from tools.runner_targets import explicit, fingerprint, read

OUT = Path("build/runner-rollout")


class TapeReader(pickle.Unpickler):
    """Only permit local state types from the extraction pass."""
    def find_class(self, module, name):
        for mod in (master_data, state, mechanics):
            if module == mod.__name__ and name in {
                "RunState", "Command", "Color", "FragType", "Crystal", "Fragment", "FragmentIcon",
                "SupportOnFacility", "SkillTags", "RunGoal", "PendingEvent", "EventChoice", "EventEffect"
            }:
                return getattr(mod, name)
        raise pickle.UnpicklingError((module, name))


def load_tape(i):
    with (OUT / f"career-{i}.bin").open("rb") as f:
        return TapeReader(f).load()


def cohort():
    runs = q.rb.load()
    saved = {r["career"]: r for r in q.saved_rows() if r["career"]}
    runs.update(saved)
    return {i: r for i, r in runs.items() if "finish" in r and 78 in r["turns"]}, set(saved)


def main():
    master = default_master()
    if not master.available:
        raise RuntimeError("Need local game database")
    roots = [Path(".")]
    if "LOCALAPPDATA" in os.environ:
        roots.extend(sorted(Path(os.environ["LOCALAPPDATA"]).glob("GM Advisor*")))
    entries, finals, runs = {}, {}, defaultdict(dict)
    for root in roots:
        for k, e in read(root / "runs/targets.json").get("runs", {}).items():
            if explicit(e):
                entries[k] = {key: v for key, v in e.items() if key in ("stats", "sp", "build", "goal")}
        files = CaptureFiles(root / "captures")
        print(root.name, len(files), flush=True)
        runner_capture.capture(files, master, finals, runs)

    expected, saved = cohort()
    keys = {fingerprint(f["card_id"], f["rank_score"], f["stats"]): k for k, f in finals.items()}
    OUT.mkdir(exist_ok=True, parents=True)
    available = []
    for i, r in expected.items():
        key = keys.get(fingerprint(r["card"], r["finish"]["rating"], r["finish"]["stats"]))
        days = runs[key]
        if set(days) != set(r["turns"]):
            print("Excluded changed archive", i, len(days), flush=True)
            continue
        states = {}
        for t, (d, post) in days.items():
            x = r["turns"][t]
            if x["player"] != d.label or x["stats"] != d.state.stats:
                raise ValueError(f"Different board {i}/{t}")
            for s in (d.state, post):
                if s:
                    s.run_id = str(i)
                    s.start_time = ""
                    s.race_result = s.event = None
                    s.chains = []
                    s.inspirations = {}
            states[t] = d.state, post
        entry = entries[key] if i in saved else None
        with (OUT / f"career-{i}.bin").open("wb") as file:
            pickle.dump((entry, states), file, protocol=5)
        available.append(i)
    print("Cached", len(available), "careers", flush=True)
    for i in available:
        load_tape(i)
    (OUT / "available.json").write_text(json.dumps(available), encoding="utf-8")


if __name__ == "__main__":
    main()
