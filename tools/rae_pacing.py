"""Offline paired Grand Masters pacing study. Run python -m tools.rae_pacing."""
import csv
import os
import random
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
from copy import copy
from functools import cache
from pathlib import Path
from unittest.mock import patch

from gm import calendar, evaluate, pacing, runlog
from gm.finish import parse_finish
from gm.io import load_config
from gm.mechanics import Color, fragments_awarded, wisdom_color_probs
from gm.parse import GODDESS_COLOR, default_master
from tools.blue_replay import read_packets

OUT = Path("build/rae_pacing")
BASE_PACE = pacing.pace
POLICIES = ("stable", "count", "calendar", "junior", "rae", "experimental", "experimental_rae",
            "flexible")


@cache
def probabilities(colors, mix):
    return wisdom_color_probs(colors, dict(mix))


def cached_probs(colors, mix):
    return probabilities(tuple(colors), tuple(mix.items())).copy()


def observe(packet, raw):
    """Count active effects once per career/turn even across repeated responses."""
    data = packet.get("data", packet)
    if not isinstance(data, dict) or not (venus := data.get("venus_data_set")):
        return
    c = data.get("chara_info") or {}
    t, key = c.get("turn"), c.get("single_mode_chara_id")
    if not t or not key:
        return
    r = raw.setdefault(str(key), {"active": {}, "first": {}, "last": {}})
    levels = {GODDESS_COLOR[x["chara_id"]].value: x["venus_level"]
              for x in venus.get("venus_chara_info_array") or [] if x["chara_id"] in GODDESS_COLOR}
    if levels:
        r["first"].setdefault(t, levels)
        r["last"][t] = levels
    for x in venus.get("venus_spirit_active_effect_info_array") or []:
        if x.get("begin_turn") == t:
            color = GODDESS_COLOR.get(x.get("chara_id"))
            r["active"][t] = color.value if color else "?"


def capture():
    master = default_master()
    if not master.available:
        raise RuntimeError("The study needs the game master database")
    runs, finals, raw = defaultdict(dict), {}, {}

    def packets(files):
        for p in read_packets(files):
            if p.kind == "R":
                observe(p.data, raw)
                if f := parse_finish(p.data, master):
                    finals[f["run_id"]] = f["rank_score"], sum(f["stats"].values()), f["card_id"]
            yield p

    for root in [Path("."), *sorted(Path(os.environ["LOCALAPPDATA"]).glob("GM Advisor*"))]:
        files = runlog.CaptureFiles(root / "captures")
        for d in runlog.turn_decisions(packets(files), master):
            if d.run_id and d.state.scenario_id == 5:
                run = runs[d.run_id]
                if d.turn not in run or d.ns > run[d.turn].ns:
                    run[d.turn] = d
        print(root.name, len(files), len(runs), flush=True)
    return runs, finals, raw


def study_pace(turn, filled, wisdom_ready, total_levels, include_junior_red=False, buffer=1,
               *, starts, rae, flexible=False):
    """Use known year starts for deadlines only. Keep the actual count for pressure."""
    year = calendar.year(turn)
    # A projected hold can cross New Year. The projected activation was on turn-1.
    start = starts.get(year, total_levels - int((turn - 1) % 24 > 0))
    offset = pacing.YEAR_START_BURSTS.get(year, 0) - start if year in (2, 3) else 0
    p = BASE_PACE(turn, filled, wisdom_ready, total_levels + offset, include_junior_red, buffer)
    if rae and year == 1 and total_levels < 3:
        # Reserve four doubles plus the pop for each intervening tree.
        deadline = pacing.latest_pop_before(24, buffer)
        if not flexible:
            deadline -= (2 - total_levels) * (pacing.min_collect_turns(0) + 1)
        p.deadline = deadline
        p.deadline_reason = f"Junior use {total_levels+1} by T{deadline}"
        p.red_tree = False
        p.slack = deadline - turn - pacing.min_collect_turns(filled)
        p.min_doubles = pacing.required_doubles(deadline - turn + 1, filled)
    target = 4 if rae else pacing.BURST_TARGETS[1]
    if turn <= 24:
        expected = target * turn / 24
    elif turn <= 72:
        expected = target + (turn - 24) / 6
    else:
        # One final use across T73-78. Do not wrap Senior's progress back to January.
        expected = target + 8 + (turn - 72) / 6
    have = total_levels + filled / 8
    p.burst_deficit = round(expected - have, 2)
    p.bursts_vs_target = f"{have:.1f} bursts vs ~{expected:.1f} on pace"
    return p


def rank(d, cfg, policy, count, starts):
    s = copy(d.state)
    rae = policy.endswith("rae") or policy == "flexible"
    corrected = policy not in ("stable", "experimental")
    s.bursts_done = count if corrected else sum(s.goddess_levels.values())
    junior = policy == "junior" or (rae and (count >= 3 or d.turn == 24))
    cfg = dict(cfg, stable_wisdom=False, advisor="experimental" if policy.startswith("experimental") else "stable",
               pacing=dict(cfg["pacing"], junior_red=junior, rae=False))
    pace = BASE_PACE
    if corrected and policy != "count":
        def pace(*args, include_junior_red=False, buffer=1, **_):
            return study_pace(*args, include_junior_red=include_junior_red, buffer=buffer,
                              starts=starts, rae=rae, flexible=policy == "flexible")
    with patch.object(pacing, "pace", pace):
        a = evaluate.advise(s, cfg)
    choices = {x.label: x for x in a.ranked}
    if not choices:
        return None
    top = a.ranked[0]
    frag = top.command.fragment
    slots = 0 if s.wisdom_ready or not frag else fragments_awarded(
        len(s.tree), 2 if top.command.objective else frag.count)
    return dict(pick=top.label, deadline=a.pace.deadline, red=a.pace.red_tree,
                pressure=round(pacing.pressure(a.pace), 4), slots=slots,
                risk=top.command.fail_rate, eligible=len(choices)>1 and d.label in choices,
                gap=round(top.score-choices[d.label].score, 3) if d.label in choices else None)


def replay(item):
    index, run, end = item
    cfg = load_config()
    starts, count, rows = {1: 0}, 0, []
    with patch.object(evaluate, "wisdom_color_probs", cached_probs), \
            patch.object(evaluate, "skill_advice", lambda *a: None), \
            patch.object(evaluate.planner, "outline", lambda *a: None):
        for t in range(1, end + 1):
            d = run[t]
            s = d.state
            if t in (25, 49, 73):
                starts[calendar.year(t)] = count
            row = dict(career=index, turn=t, complete=end == 78, player=d.label, uses=count,
                       levels=sum(s.goddess_levels.values()), ready=s.wisdom_ready, shards=len(s.tree),
                       goal=any(c.enabled and c.objective for c in s.commands),
                       color=s.wisdom_color.value if s.wisdom_color else "")
            options = {}
            for policy in POLICIES:
                if policy == "count" and row["levels"] == count:
                    result = options["stable"]
                elif policy == "calendar" and t < 24 and not s.wisdom_ready:
                    result = options["count"]
                elif policy == "junior" and t > 24:
                    result = options["calendar"]
                elif policy == "flexible" and (t > 24 or count >= 2):
                    result = options["rae"]
                else:
                    result = rank(d, cfg, policy, count, starts)
                options[policy] = result
                if result:
                    row.update({policy+"_"+k: v for k, v in result.items()})
            row["judged"] = all(x and x["eligible"] for x in options.values())
            if t == 24 and s.wisdom_color == Color.RED:
                # Sensitivity only. active_value checks the calendar constant directly.
                with patch.object(calendar, "RED_ANCHORS", (24, 48, 72, 78)):
                    row["with_t24_bonus"] = rank(d, cfg, "rae", count, starts)["pick"]
            rows.append(row)
            count += int(bool(d.absorbed))
    return rows


def valid_prefix(run, raw):
    """Stop at the first missing or unverified decision. Never fill gaps from future levels."""
    levels = Counter()
    for t in range(1, 79):
        if t not in run:
            return t-1, "gap"
        d = run[t]
        if d.state.absorbed_this_turn or raw["active"].get(t) != (d.absorbed.value if d.absorbed else None):
            return t-1, "activation"
        if any(min(5, levels[c]) != n for c, n in d.state.goddess_levels.items()):
            return t-1, "levels"
        if d.absorbed:
            levels[d.absorbed] += 1
    return 78, "full"


def save(name, rows):
    with (OUT/name).open("w", encoding="utf8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(dict.fromkeys(k for row in rows for k in row)))
        w.writeheader()
        w.writerows(rows)


def compare(rows, ref, alt):
    a, b = ref+"_pick", alt+"_pick"
    changed = [r for r in rows if r[a] != r[b]]
    wins = [r for r in changed if r[b] == r["player"]]
    losses = [r for r in changed if r[a] == r["player"]]
    ready = [r for r in rows if r["ready"]]
    def timing(label):
        return sum(r[label].startswith("absorb") == r["player"].startswith("absorb") for r in ready)
    def fragments(mode):
        return sum(r[mode+"_slots"] * (1-r[mode+"_risk"]) for r in changed)
    cohorts = defaultdict(list)
    for r in rows:
        cohorts[r["career"]].append(int(r[b] == r["player"]) - int(r[a] == r["player"]))
    rng = random.Random(741)
    groups = [(sum(v), len(v)) for v in cohorts.values()]
    def sample():
        net, n = zip(*rng.choices(groups, k=len(groups)))
        return round(100 * sum(net) / sum(n), 3)
    intervals = sorted(sample() for _ in range(5000)) if wins or losses else [0]*5000
    return dict(reference=ref, variant=alt, judged=len(rows), changed=len(changed),
                careers_changed=len({r["career"] for r in changed}),
                reference_exact=sum(r[a] == r["player"] for r in rows),
                variant_exact=sum(r[b] == r["player"] for r in rows),
                gains=len(wins), losses=len(losses), ready=len(ready),
                delta_pp_low=intervals[125], delta_pp_high=intervals[4874],
                reference_timing=timing(a), variant_timing=timing(b),
                deadline_changes=sum(r[ref+"_deadline"] != r[alt+"_deadline"] for r in rows),
                extra_expected_fragments=round(fragments(alt)-fragments(ref), 2))


def summarize(rows):
    eligible = [r for r in rows if r["judged"]]
    groups = {"all": eligible, "complete": [r for r in eligible if r["complete"]]}
    for lo, hi in ((1, 24), (25, 48), (49, 72), (73, 78)):
        groups[f"T{lo}-{hi}"] = [r for r in eligible if lo <= r["turn"] <= hi]
    pairs = [("stable", "count"), ("count", "calendar"), ("calendar", "junior"),
             ("calendar", "rae"), ("stable", "rae"), ("experimental", "experimental_rae"),
             ("stable", "flexible")]
    return [dict(group=name, **compare(group, a, b))
            for name, group in groups.items() for a, b in pairs]


def prepare(runs, finals, raw):
    tasks, audit = [], []
    for i, key in enumerate(sorted(runs, key=lambda k: min(d.ns for d in runs[k].values())), 1):
        run = runs[key]
        end, reason = valid_prefix(run, raw[key]) if key in raw else (0, "missing effects")
        row = dict(career=i, end=end, reason=reason, recorded=len(run))
        audit.append(row)
        if not end:
            continue
        tasks.append((i, run, end))
        if end == 78 and key in finals and finals[key][2] == run[78].state.card_id:
            row["rating"], row["stats"] = finals[key][:2]
        uses = Counter()
        for t in range(1, end+1):
            if run[t].absorbed:
                uses[run[t].absorbed] += 1
            if t not in (24, 48, 72, 78):
                continue
            row[f"uses{t}"] = sum(uses.values())
            row[f"levels{t}"] = sum(min(v, 5) for v in uses.values())
            final_levels = raw[key]["last"].get(t)
            if final_levels:
                row[f"verified{t}"] = final_levels == {c.value: min(5, uses[c]) for c in Color}
            row[f"red{t}"] = run[t].absorbed == Color.RED
            row[f"race{t}"] = run[t].action == "race"
            row[f"goal{t}"] = any(c.objective and c.enabled for c in run[t].state.commands)
            checkpoint = raw[key]["last"].get(t) if t == 78 else raw[key]["first"].get(t+1)
            if checkpoint:
                row[f"checkpoint{t}"] = sum(checkpoint.values())
            if t < end:
                nxt = run[t+1].state
                row[f"shards{t}"] = len(nxt.tree)
                row[f"ready{t}"] = nxt.wisdom_ready
    return tasks, audit


def analyze(runs, finals, raw):
    OUT.mkdir(exist_ok=True, parents=True)
    tasks, audit = prepare(runs, finals, raw)
    save("audit.csv", audit)
    print(len(tasks), "prefixes", sum(x[2] for x in tasks), "turns", flush=True)
    rows = []
    with ProcessPoolExecutor(4) as pool:
        for i, batch in enumerate(pool.map(replay, tasks), 1):
            rows.extend(batch)
            if i % 10 == 0:
                print(i, len(rows), flush=True)
    save("decisions.csv", rows)
    save("comparison.csv", summarize(rows))
    print("Saved", len(rows), flush=True)


if __name__ == "__main__":
    analyze(*capture())
