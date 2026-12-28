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
import json
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from gm import report, retention  # noqa: E402
from gm.io import load_config  # noqa: E402
from gm.runlog import CaptureFiles  # noqa: E402
from gm.reporting import FINAL_TURN, read_pair  # noqa: E402


def publish(path: Path, text: str):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        tmp = Path(f.name)
    try:
        tmp.write_text(text, encoding="utf-8")
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)


def repair_kind(c, out: Path, logs: Path) -> str | None:
    if c.turns[0] >= FINAL_TURN:
        return None  # No earlier packets to rebuild from. Preserve any fuller saved report.
    md, html = out / f"{c.slug}.md", out / f"{c.slug}.html"
    log = logs / f"{c.slug}.json"
    if not c.final and c.turns[1] < FINAL_TURN and not any(p.exists() for p in (log, md, html)):
        return None  # don't create new reports for abandoned or active careers
    pair = read_pair(log, md, c.run_id)
    if not pair:
        return "rebuild"
    _, data, _, raw = pair
    turns = data.get("turns", [0, 0])
    pruned = (data.get("final") and not c.final) or turns[-1] > c.turns[1] or 0 < turns[0] < c.turns[0]
    if not pruned:
        if (c.final and not data.get("final")) or turns[-1] < c.turns[1] or turns[0] > c.turns[0]:
            return "rebuild"
        if data.get("game_database") is False:
            from gm.parse import default_master
            if default_master().available:
                return "rebuild"
        if not raw.startswith(f"# Career {c.index}:".encode()) or b"decision screens" not in raw:
            return "rebuild"
    try:
        page = html.read_text(encoding="utf-8")
    except (OSError, ValueError):
        return "html"
    if not page.rstrip().endswith("</html>") or f"(run {c.run_id})" not in page:
        return "html"
    return None


def update_last(out: Path, every: list):
    for c in sorted(every, key=lambda c: c.last_ns, reverse=True):
        if c.turns[0] >= FINAL_TURN:
            continue
        try:
            md, page = [(out / f"{c.slug}.{ext}").read_text(encoding="utf-8") for ext in ("md", "html")]
        except (OSError, ValueError):
            continue
        if md.strip() and page.rstrip().endswith("</html>"):
            publish(out / "last.md", md)
            publish(out / "last.html", page)
            return


def result_logs(logs: Path | None, every: list, built: list):
    """Merge archived decisions with current career metadata, one log at a time."""
    from gm import results
    current = {c.run_id: c for c in every}
    fresh = {c.run_id for c in built if c.screens}
    archived = set()
    for p in sorted(logs.glob("career-*.json")) if logs and logs.is_dir() else ():
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
            run = str(d["run_id"])
            if run in fresh:
                continue
            c = current.get(run)
            if c and c.archived:
                d = {**d, "started": results.started(c.first_ns),
                     "milestones": c.milestones or d.get("milestones", {})}
            elif c and c.turns[0] < FINAL_TURN:
                d = {**report.career_json(c), "screens": d.get("screens") or []}
            results.record(d)  # a damaged archived log must not block other careers
        except (OSError, ValueError, KeyError, TypeError, AttributeError, IndexError):
            continue
        archived.add(run)
        yield d
    for c in every:
        if c.run_id not in archived:
            yield report.career_json(c)


def write_results(out: Path, logs: Path | None, every: list, built: list) -> int:
    """The past results page, including careers whose captures are gone."""
    from gm import results
    rows = results.collect(result_logs(logs, every, built))
    md = results.render(rows)
    publish(out / "results.md", md.replace(results.CHART + "\n", ""))
    publish(out / "results.html", results.to_html(md, rows))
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
    ap.add_argument("--repair", action="store_true", help="repair incomplete reports alongside any requested run")
    ap.add_argument("--index-captures", action="store_true", help=argparse.SUPPRESS)
    ap.add_argument("--exclude-run", help="leave this active career alone during automatic repair")
    ap.add_argument("--until", type=int, help="ignore capture files with a later timestamp (ns)")
    ap.add_argument("--check", action="store_true", help="print the compare tools' headline numbers")
    ap.add_argument("--json", type=Path, help="also write each career's decision log as JSON here (runs/feedback)")
    a = ap.parse_args(argv)
    if a.repair and (not a.json or a.last or a.career is not None):
        ap.error("--repair requires --json and supports only --run-id as a selector")
    managed = a.dir.resolve() == HOME / "captures"
    if a.index_captures and (not managed or a.until is not None or not a.json
                             or a.json.resolve() != HOME / "runs" / "feedback"
                             or a.out.resolve() != HOME / "runs" / "report"):
        ap.error("capture indexing requires the app's own capture and report folders")
    cfg = load_config(a.config)
    cfg["advisor"] = a.advisor
    t0 = time.time()
    files = CaptureFiles(a.dir, a.until)
    starts = {}
    index = retention.load_index(HOME) if managed else {}
    archived = {run: item for run, item in index.items() if item["state"] != "ready"
                and (a.until is None or item["starts"][0] <= a.until)}
    every = report.careers_in(files.responses(), starts=starts, archived=archived)
    if a.index_captures:
        retention.remember(HOME, index, every, starts)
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
    if only and only <= archived.keys():
        print("This career's captures were cleaned after upload. Its saved report and decision log are unchanged.")
        return 0
    if a.repair:
        only = only or set()
        pages = 0
        for c in every:
            if c.run_id == a.exclude_run or c.run_id in only:
                continue
            kind = repair_kind(c, a.out, a.json)
            if kind == "rebuild" and not c.archived:
                only.add(c.run_id)
            elif kind == "html":
                md = (a.out / f"{c.slug}.md").read_text(encoding="utf-8")
                publish(a.out / f"{c.slug}.html", report.md_to_html(md, f"Career {c.index}"))
                pages += 1
        if not only:
            if pages:
                update_last(a.out, every)
            print(f"Restored {pages} HTML reports" if pages else "No career reports need repair")
            return 0
    b = report.build_archive(files, cfg, every, starts, only)
    a.out.mkdir(parents=True, exist_ok=True)
    written = []
    for c in b.careers:
        if not c.screens:
            continue
        if c.turns[0] >= FINAL_TURN:
            print(f"Skipping run {c.run_id}: only the final turn was captured")
            continue
        md = report.render_career(c)
        publish(a.out / f"{c.slug}.md", md)
        publish(a.out / f"{c.slug}.html", report.md_to_html(md, f"Career {c.index}"))
        if a.json:
            from gm.version import VERSION
            a.json.mkdir(parents=True, exist_ok=True)
            publish(a.json / f"{c.slug}.json", json.dumps(
                {**report.career_json(c, VERSION), "advisor": a.advisor}, ensure_ascii=False, indent=1))
        written.append(c)
    if written:
        update_last(a.out, every)
    write_results(a.out, a.json, every, written)
    if only is None:
        idx = report.render_index(b)
        if archived:
            idx += "\n## Saved reports from sent careers\n\n"
            idx += "".join(f"- [{c.slug}]({c.slug}.md)\n" for c in every if c.archived)
        (a.out / "index.md").write_text(idx, encoding="utf-8")
        (a.out / "index.html").write_text(report.md_to_html(idx, "Rice Shower Advisor run reports"), encoding="utf-8")
    empty = [c for c in b.careers if not c.screens]
    print(f"{len(files)} files, {len(b.careers)} careers: {len(written)} reports written to {a.out}"
          + (f" ({len(empty)} with no decision screens: run {', '.join(c.run_id for c in empty)})" if empty else "")
          + f" in {time.time() - t0:.0f}s")
    if a.check:
        for k, v in report.check(b).items():
            print(f"  {k}: {report.pct(*v)}")
    if a.run_id and not any(c.run_id == a.run_id for c in written):
        if a.repair and any(c.run_id == a.run_id and c.turns[0] >= FINAL_TURN for c in b.careers):
            return 0  # an automatic finish notification with no earlier packets
        print(f"No decision screens found for career {a.run_id}. Check the capture folder and rebuild reports.")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
