"""Milestone 9: a post-run report per career, from a capture folder.

    py tools\\report.py captures                    # every career -> runs\\report\\
    py tools\\report.py captures --career 3         # only the 3rd career seen
    py tools\\report.py captures --run-id 3984      # only that career
    py tools\\report.py captures --last             # only the most recent career
    py tools\\report.py captures --out runs\\x      # another output folder
    py tools\\report.py captures --check            # also print the compare tools' numbers

Writes `<out>/career-NN-<run_id>.md` (+ .html) per career with decisions, `index.md` (+ .html)
with the cross-career rollup, and `last.md` / `last.html`, a copy of the most recent career's
report (the panel links to it at /report/last.html). `results.md` (+ .html) compares how the
finished careers ended (gm/results.py). See gm/report.py. Reports are generated
from raw captures: keep them under runs/ (git-ignored), never commit them.
"""
from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from gm import report  # noqa: E402
from gm.io import load_config  # noqa: E402
from gm.runlog import read_packets  # noqa: E402


def write_results(out: Path, logs: Path | None, every: list, built: list) -> int:
    """The past results page: every career of the capture, plus the decision logs written before
    (careers whose captures are gone, and the ones not rebuilt this time)."""
    import json

    from gm import results
    by = {}
    for p in sorted(logs.glob("career-*.json")) if logs and logs.is_dir() else ():
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
            by[str(d["run_id"])] = d
        except (OSError, ValueError, KeyError, TypeError):
            continue
    fresh = {c.run_id for c in built if c.screens}
    for c in [*every, *built]:                         # `built` last: it has the decisions
        new = report.career_json(c)
        if c.run_id not in fresh and c.run_id in by:
            new["screens"] = by[c.run_id].get("screens") or []
        by[c.run_id] = new
    rows = results.collect(by.values())
    md = results.render(rows)
    (out / "results.md").write_text(md.replace(results.CHART + "\n", ""), encoding="utf-8")
    (out / "results.html").write_text(results.to_html(md, rows), encoding="utf-8")
    return len(rows)


def main(argv=None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser()
    ap.add_argument("dir", type=Path)
    from gm.paths import ROOT as HOME
    ap.add_argument("--out", type=Path, default=HOME / "runs" / "report")
    ap.add_argument("--config", type=Path)
    ap.add_argument("--advisor", choices=("stable", "experimental"), default="stable")
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--career", type=int, help="only the Nth career seen (1-based)")
    g.add_argument("--run-id", help="only this career (chara_info.single_mode_chara_id)")
    g.add_argument("--last", action="store_true", help="only the most recent career")
    ap.add_argument("--until", type=int, help="ignore capture files with a later timestamp (ns)")
    ap.add_argument("--check", action="store_true", help="print the compare tools' headline numbers")
    ap.add_argument("--json", type=Path, help="also write each career's decision log as JSON here (runs/feedback)")
    a = ap.parse_args(argv)
    cfg = load_config(a.config)
    cfg["advisor"] = a.advisor
    t0 = time.time()
    packets, nfiles = read_packets(a.dir, a.until)
    every = report.careers_in(packets)
    only = None
    if a.career is not None:
        pick = [c for c in every if c.index == a.career]
        if not pick:
            print(f"no career {a.career}: the capture has {len(every)}")
            return 1
        only = {pick[0].run_id}
    elif a.run_id:
        only = {a.run_id}
    elif a.last and every:
        only = {max(every, key=lambda c: c.last_ns).run_id}
    b = report.build(packets, cfg, only)
    if only is not None:                              # keep the career numbers of the whole capture
        idx = {c.run_id: c.index for c in every}
        for c in b.careers:
            c.index = idx[c.run_id]
    a.out.mkdir(parents=True, exist_ok=True)
    written = []
    for c in b.careers:
        if not c.screens:
            continue
        md = report.render_career(c)
        (a.out / f"{c.slug}.md").write_text(md, encoding="utf-8")
        (a.out / f"{c.slug}.html").write_text(report.md_to_html(md, f"Career {c.index}"), encoding="utf-8")
        if a.json:
            import json
            from gm.version import VERSION
            a.json.mkdir(parents=True, exist_ok=True)
            (a.json / f"{c.slug}.json").write_text(json.dumps({**report.career_json(c, VERSION), "advisor": a.advisor}, ensure_ascii=False, indent=1),
                                                  encoding="utf-8")
        written.append(c)
    if written:
        last = max(written, key=lambda c: c.last_ns)
        md = report.render_career(last)
        (a.out / "last.md").write_text(md, encoding="utf-8")
        (a.out / "last.html").write_text(report.md_to_html(md, f"Career {last.index}"), encoding="utf-8")
    write_results(a.out, a.json, every, b.careers)
    if only is None:
        idx = report.render_index(b)
        (a.out / "index.md").write_text(idx, encoding="utf-8")
        (a.out / "index.html").write_text(report.md_to_html(idx, "Rice Shower Advisor run reports"), encoding="utf-8")
    empty = [c for c in b.careers if not c.screens]
    print(f"{nfiles} files, {len(b.careers)} careers: {len(written)} reports written to {a.out}"
          + (f" ({len(empty)} with no decision screens: run {', '.join(c.run_id for c in empty)})" if empty else "")
          + f" in {time.time() - t0:.0f}s")
    if a.check:
        for k, v in report.check(b).items():
            print(f"  {k}: {report.pct(*v)}")
    if a.run_id and not written:
        print(f"No decision screens found for career {a.run_id}. Check the capture folder and rebuild reports.")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
