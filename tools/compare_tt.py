"""The TT activation model (gm.activation) vs our runners' real activations, session by session.

    py tools\\compare_tt.py captures

Leave one session out: the model is built from the other sessions' races, then predicts each
of our runners' gold and white activations in the held-out session (its skills, style, Wit and
the race's slot), against the counts in its score lines (raw score 56 gold, 57 white).
"""
from __future__ import annotations

import argparse
import statistics
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from gm import activation  # noqa: E402
from gm.parse import default_master  # noqa: E402
from gm.runlog import read_packets  # noqa: E402

STYLE = {1: "nige", 2: "senko", 3: "sashi", 4: "oikomi"}


def session_packets(packets):
    """Each TT session's result packet (the one with races and replays)."""
    return [p for p in packets if p.kind == "R" and isinstance(p.data, dict)
            and isinstance(p.data.get("data", p.data), dict) and p.data.get("data", p.data).get("race_result_array")]


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("dir", type=Path)
    a = ap.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    m = default_master()
    sessions = session_packets(read_packets(a.dir)[0])
    if len(sessions) < 2:
        print("needs at least 2 captured TT sessions")
        return 0
    errs = {"gold": [], "white": []}
    prior_only = {"gold": [], "white": []}
    for i, held in enumerate(sessions):
        model = activation.Model(activation.observe(sessions[:i] + sessions[i + 1:], m), m)
        bare = activation.Model(None, m)
        d = held.data.get("data", held.data)
        for st, rr in zip(d["race_start_params_array"], d["race_result_array"]):
            horses = {h["frame_order"]: h for h in st["race_horse_data_array"]}
            course = m.course_sets.get(m.instance_course.get(st["race_instance_id"]))
            if course is None:
                continue
            ctx = activation.race_context(course, st["season"], st["weather"], st["ground_condition"])
            for c in rr["chara_result_array"]:
                if c.get("team_id") != 1:
                    continue
                h = horses[c["frame_order"]]
                real = {s["raw_score_id"]: s["num"] for s in c.get("score_array") or ()}
                for name, mod in (("model", model), ("prior", bare)):
                    pred = {"gold": 0.0, "white": 0.0}
                    for sk in h.get("skill_array") or ():
                        sid = sk["skill_id"]
                        meta = m.skill_meta.get(sid)
                        if meta is None or meta.rarity not in (1, 2):
                            continue
                        hctx = {**ctx, "running_style": h["running_style"]}
                        if not activation.eligible(sid, hctx, m):
                            continue
                        lot = m.skill_trigger.get(sid, ("", "", True))[2]
                        p = mod.trigger_rate(sid) * (activation.wit_roll(h["wiz"]) if lot else 1.0)
                        pred["gold" if meta.rarity == 2 else "white"] += p
                    for k, rid in (("gold", 56), ("white", 57)):
                        (errs if name == "model" else prior_only)[k].append(pred[k] - real.get(rid, 0))
    for label, e in (("prior only", prior_only), ("with captures", errs)):
        print(f"{label:14} " + " · ".join(
            f"{k}: bias {statistics.mean(v):+.2f}, mean |err| {statistics.mean(abs(x) for x in v):.2f} per runner"
            for k, v in e.items()) + f"  ({len(e['gold'])} runner-races, {len(sessions)} sessions held out in turn)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
