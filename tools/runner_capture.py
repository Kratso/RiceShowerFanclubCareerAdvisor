"""Join recorded GM decisions, refreshed previews and verified career outcomes locally."""
import json
import os
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor
from copy import copy
from pathlib import Path
from unittest.mock import patch

from gm import evaluate as ev, rating, runlog
from gm.finish import parse_finish
from gm.io import load_config
from gm.parse import default_master, parse_response
from gm.state import STATS
from gm.targets import resolve_targets
from tools.blue_replay import read_packets

OUT = Path("build/runner-benchmark")


def capture(files, master, finals, runs):
    refreshed = {}

    def packets():
        for p in read_packets(files):
            if p.kind == "R":
                data = p.data.get("data", p.data)
                if isinstance(data, dict):
                    if data.get("single_mode_finish_common"):
                        f = parse_finish(p.data, master)
                        if f and f["run_id"] and f["rank_score"]:
                            finals[f["run_id"]] = f
                    if (data.get("venus_data_set") or {}).get("venus_spirit_active_effect_info_array") and not data.get("command_result"):
                        s = parse_response(p.data, master)
                        if s and s.activated_wisdom and not s.event and s.commands:
                            refreshed.setdefault((s.run_id, s.turn), (p.ns, s))
            yield p

    for d in runlog.turn_decisions(packets(), master):
        if not d.run_id or d.state.scenario_id != 5:
            continue
        run = runs[d.run_id]
        if d.turn in run and run[d.turn][0].ns >= d.ns:
            continue
        post = None
        if d.absorbed and (d.run_id, d.turn) in refreshed:
            ns, s = refreshed[d.run_id, d.turn]
            if ns < d.ns and s.stats == d.state.stats and s.activated_wisdom == d.absorbed:
                post = s
        run[d.turn] = d, post


def board(s, cfg, master, store=None):
    picks = {}
    for mode in ("stable", "experimental"):
        ranked = ev.advise(copy(s), dict(cfg, advisor=mode), store=store).ranked
        picks[mode] = ranked[0].label if ranked else None
    trains = {c.id: dict(g=c.gains, sp=c.sp, en=c.energy, fail=c.fail_rate,
                         hints=sum(a.has_hint for a in c.supports if not a.is_friend),
                         heads=sum(not a.is_friend for a in c.supports),
                         group=any(a.is_ancestors for a in c.supports),
                         slots=c.fragment.count if c.fragment else 0)
              for c in s.commands if c.enabled and c.kind == "train"}
    return dict(**picks, energy=s.energy, mood=s.mood, sp=s.skill_pts, stats=s.stats,
                rating=rating.estimate(rating.chara_of(s), master), tips=sum(s.skill_tips.values()),
                bonds=sum(s.deck_cards.values()), tree=len(s.tree), levels=sum(s.goddess_levels.values()),
                ready=s.wisdom_color, dates=s.goddess_outings_done, trains=trains,
                objective=any(c.enabled and c.objective for c in s.commands))


def replay(item, store=None):
    run, f = item
    cfg, master = load_config(), default_master()
    # Keep the original pair that defines the first-disagreement cohort.
    cfg["stable_wisdom"] = cfg["pacing"]["rae"] = False
    first = run[min(run)][0].state
    target = resolve_targets(first, cfg, store)
    out = dict(card=first.card_id, deck=sorted(first.deck_cards), build=target.build, targets=target.stats,
               caps={k: first.cap(k) for k in STATS}, turns={})
    if f and f["card_id"] == first.card_id:
        out["finish"] = dict(stats=f["stats"], rating=f["rank_score"], skills=len(f["skills"]))
    # Keep both advisors' action scoring. Skip display-only work after ranking.
    with patch.object(ev, "skill_advice", return_value=None), patch.object(ev.planner, "outline", return_value=None):
        for t, (d, post) in sorted(run.items()):
            row = board(d.state, cfg, master, store)
            row.update(action=d.action, player=d.label, pop=d.absorbed)
            if post:
                row["post"] = board(post, cfg, master, store)
            out["turns"][t] = row
    return out


def main():
    master = default_master()
    if not master.available or not master.skill_grade:
        raise RuntimeError("Need local game database")
    finals, runs = {}, defaultdict(dict)
    roots = [Path(".")]
    if "LOCALAPPDATA" in os.environ:
        roots.extend(sorted(Path(os.environ["LOCALAPPDATA"]).glob("GM Advisor*")))
    for root in roots:
        files = runlog.CaptureFiles(root / "captures")
        print(root.name, len(files), flush=True)
        capture(files, master, finals, runs)
        print(len(runs), "careers", sum(map(len, runs.values())), "decisions", len(finals), "finishes", flush=True)
    OUT.mkdir(exist_ok=True, parents=True)
    ordered = sorted(runs, key=lambda k: min(d.ns for d, _ in runs[k].values()))
    print("Linked", sum(k in finals for k in ordered), flush=True)
    with ProcessPoolExecutor(4) as pool, (OUT / "runs.jsonl").open("w", encoding="utf-8") as file:
        for i, data in enumerate(pool.map(replay, [(runs[k], finals.get(k)) for k in ordered]), 1):
            print(json.dumps(data), file=file, flush=True)
            if i % 20 == 0:
                print(i, "replayed", flush=True)
    print("Done", len(ordered))


if __name__ == "__main__":
    main()
