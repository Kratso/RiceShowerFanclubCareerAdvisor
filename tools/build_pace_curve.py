"""Build the stat-by-turn reference curve the scorer's projection and pace use.

    py tools\\build_pace_curve.py captures                  # writes data/pace_curve.json
    py tools\\build_pace_curve.py captures --check          # also: leave-one-out projection error
    py tools\\build_pace_curve.py captures --min-turns 60   # only careers with 60+ turns seen

Reads every `<ns>R.msgpack` career response, keeps the last state of each turn per career
(`single_mode_chara_id`), and averages the per-turn gains over the careers:

    gains[t][stat] = mean over careers of stat(t) - stat(t-1)      (both turns seen)
    gains[t]["sp"] = mean SP earned on turn t (drops from buying skills count as 0)
    start[stat]    = mean turn-1 stats (careers that start in the capture)

The file is small and committed; `gm.targets.load_curve` falls back to a flat curve
without it. Only careers that reach `--min-turns` distinct turns are used, so a career
still in progress doesn't skew the late turns.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import msgpack  # noqa: E402

from gm import calendar as cal  # noqa: E402
from gm.state import STATS  # noqa: E402

KEYS = {"speed": "speed", "stamina": "stamina", "power": "power", "guts": "guts", "wit": "wiz"}


def _ns(p: Path) -> int:
    try:
        return int(p.stem[:-1])
    except ValueError:
        return 0


def careers(folder: Path, until: int | None = None) -> dict[str, dict]:
    """career id -> {"name": card id, "turns": {turn: {stat: v, "sp": sp}}} (last packet of each turn)."""
    out: dict[str, dict] = {}
    for p in sorted(folder.glob("*R.msgpack"), key=_ns):
        if until is not None and _ns(p) > until:
            continue
        try:
            d = msgpack.unpackb(p.read_bytes(), raw=False, strict_map_key=False)
        except Exception:       # noqa: BLE001 – a half-written file
            continue
        c = (d.get("data") or {}).get("chara_info") if isinstance(d, dict) else None
        if not isinstance(c, dict) or not c.get("turn"):
            continue
        cid = str(c.get("single_mode_chara_id") or c.get("start_time"))
        run = out.setdefault(cid, {"card_id": c.get("card_id"), "turns": {}})
        run["turns"][int(c["turn"])] = {**{s: int(c.get(k, 0)) for s, k in KEYS.items()},
                                        "sp": int(c.get("skill_point", 0))}
    return out


def build(runs: dict[str, dict], last_turn: int = cal.LAST_TURN) -> dict:
    gains: dict[int, dict[str, float]] = {}
    for t in range(2, last_turn + 1):
        rows = [(r["turns"][t - 1], r["turns"][t]) for r in runs.values() if t in r["turns"] and t - 1 in r["turns"]]
        if not rows:
            continue
        g = {s: sum(b[s] - a[s] for a, b in rows) / len(rows) for s in STATS}
        g["sp"] = sum(max(b["sp"] - a["sp"], 0) for a, b in rows) / len(rows)
        g["n"] = len(rows)
        gains[t] = {k: round(v, 2) for k, v in g.items()}
    starts = [r["turns"][1] for r in runs.values() if 1 in r["turns"]]
    start = {s: round(sum(x[s] for x in starts) / len(starts), 1) for s in STATS} if starts else {}
    finals = [r["turns"][last_turn] for r in runs.values() if last_turn in r["turns"]]
    final = {s: round(sum(x[s] for x in finals) / len(finals), 1) for s in STATS} if finals else {}
    return {"version": 1, "last_turn": last_turn, "runs": len(runs),
            "careers": {cid: {"card_id": r["card_id"], "turns": [min(r["turns"]), max(r["turns"])]} for cid, r in runs.items()},
            "start": start, "final": final, "gains": {str(t): g for t, g in sorted(gains.items())}}


def check(runs: dict[str, dict], turns=(12, 24, 36, 48, 60, 72)) -> list[str]:
    """Leave-one-out: project each career from a curve built on the others; error vs its turn-78 stats."""
    from gm.io import load_config
    from gm.state import RunState
    from gm.targets import curve_from_dict, fallback_curve, project
    cfg = load_config()
    lines = ["| career | turn | method | " + " | ".join(STATS) + " | mean abs err |", "|---" * (len(STATS) + 4) + "|"]
    errs: dict[tuple[str, int], list[float]] = {}
    for cid, r in runs.items():
        if cal.LAST_TURN not in r["turns"]:
            continue
        others = {k: v for k, v in runs.items() if k != cid}
        curves = {"curve": curve_from_dict(build(others)) if others else None, "fallback": fallback_curve()}
        final = r["turns"][cal.LAST_TURN]
        for t in turns:
            if t not in r["turns"]:
                continue
            st = RunState(turn=t, stats={s: r["turns"][t][s] for s in STATS}, energy=50)
            for name, curve in curves.items():
                if curve is None:
                    continue
                pr = project(st, curve, cfg)
                diff = [pr[s][0] - final[s] for s in STATS]
                mae = sum(abs(x) for x in diff) / len(diff)
                errs.setdefault((name, t), []).append(mae)
                lines.append(f"| {cid} | {t} | {name} | " + " | ".join(f"{x:+d}" for x in diff) + f" | {mae:.0f} |")
    lines.append("")
    lines.append("Mean abs error per stat, over careers: " + "; ".join(
        f"t{t} {name} {sum(v) / len(v):.0f}" for (name, t), v in sorted(errs.items(), key=lambda kv: (kv[0][1], kv[0][0]))))
    return lines


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("dir", type=Path)
    ap.add_argument("--out", type=Path, default=ROOT / "data" / "pace_curve.json")
    ap.add_argument("--min-turns", type=int, default=60, help="skip careers with fewer distinct turns seen")
    ap.add_argument("--until", type=int, help="ignore capture files with a later timestamp (ns)")
    ap.add_argument("--check", action="store_true", help="print leave-one-out projection errors")
    a = ap.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    all_runs = careers(a.dir, a.until)
    runs = {k: v for k, v in all_runs.items() if len(v["turns"]) >= a.min_turns}
    for cid, r in all_runs.items():
        used = "used" if cid in runs else f"skipped (< {a.min_turns} turns)"
        print(f"career {cid}: card {r['card_id']}, turns {min(r['turns'])}-{max(r['turns'])} ({len(r['turns'])}) {used}")
    if not runs:
        print("no complete career: nothing written")
        return 1
    d = build(runs)
    a.out.parent.mkdir(parents=True, exist_ok=True)
    a.out.write_text(json.dumps(d, indent=1) + "\n", encoding="utf-8")
    print(f"wrote {a.out} ({len(d['gains'])} turns, {d['runs']} careers)")
    if a.check:
        print("\n".join(check(runs)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
