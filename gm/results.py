"""Past results: what your finished careers have in common (runs/report/results.html).

Reports ask "did you follow the advice?"; this page asks "how did the careers end?". It uses each
career's final rating (gm.finish, or the rating on turn 78 when the end screen wasn't captured) and
looks for habits that go with better results.

Trainees differ far more than habits do, so a career is only compared with the average of the same
trainee's other careers. `link` then shuffles the ratings within each trainee to see how often
chance alone gives a link this strong. A dozen habits are tested, so one "possible" link by luck is
expected; and a link is never proof that the habit caused the result.
"""
from __future__ import annotations

import html
import random
from collections import defaultdict

LAST_TURN = 78
FULL_FROM = 3                 # captured from this turn or earlier = the whole career was seen
CHECKPOINTS = {25: "Junior", 49: "Classic", 73: "Senior"}      # first turn after each year
MIN_CAREERS = 8               # fewer comparable careers: no habits table
SHUFFLES = 4000
CLEAR, POSSIBLE = 0.01, 0.05

# key -> (label, decimals, suffix)
HABITS = {
    "followed": ("Main turns that followed the advice", 0, "%"),
    "lost": ("Points lost per main turn against the advice", 1, ""),
    "races": ("Races entered", 0, ""),
    "rests": ("Rests and outings", 0, ""),
    "wit": ("Wit trainings", 0, ""),
    "energy": ("Average energy before acting", 0, ""),
    "mood": ("Average mood (1-5)", 1, ""),
    "stats25": ("Total stats after Junior", 0, ""),
    "wisdoms25": ("Wisdoms used by the end of Junior", 1, ""),
    "stats49": ("Total stats after Classic", 0, ""),
    "wisdoms49": ("Wisdoms used by the end of Classic", 1, ""),
    "wisdoms73": ("Wisdoms used by the end of Senior", 1, ""),
}


def milestone(state) -> dict:
    """A few totals from a state (gm.report.careers_in keeps one per checkpoint)."""
    count = state.year_start_bursts if state.year_start_bursts is not None else state.total_bursts
    return {"stats": sum(state.stats.values()), "wisdoms": None if state.bursts_lower_bound else count,
            "fans": state.fans,
            "sp": state.skill_pts}


def _mean(xs) -> float | None:
    xs = [x for x in xs if x is not None]
    return sum(xs) / len(xs) if xs else None


def habits(log: dict) -> dict:
    """What the player did, from a decision log (gm.report.career_json)."""
    out: dict[str, float | None] = dict.fromkeys(HABITS)
    turns = [s for s in log.get("screens") or () if s.get("kind") == "turn"]
    if turns:
        acts = [s["player"].split(" + ")[-1] for s in turns]
        out["races"] = acts.count("race")
        out["rests"] = sum(a == "rest" or a.startswith("outing") for a in acts)
        out["wit"] = acts.count("wit")
        states = [s["state"] for s in turns if s.get("state")]
        out["energy"] = _mean([x["energy"] for x in states])
        out["mood"] = _mean([x["mood"] for x in states])
        judged = [s for s in turns if s["status"] in ("followed", "near_tie", "miss")]
        if judged:
            out["followed"] = 100 * sum(s["status"] != "miss" for s in judged) / len(judged)
            out["lost"] = sum(s["lost"] or 0 for s in judged if s["status"] != "followed") / len(judged)
    for turn, m in (log.get("milestones") or {}).items():
        for k in ("stats", "wisdoms"):
            if f"{k}{turn}" in out:
                out[f"{k}{turn}"] = m.get(k)
    return out


def record(log: dict) -> dict | None:
    """One finished career, or None: still running, or raised without turns (independent training)."""
    final, est, turns = log.get("final"), log.get("estimate"), log.get("turns") or [0, 0]
    end = final or (est if est and est.get("turn") == LAST_TURN else None)
    if not end or not end.get("rank_score") or turns[0] >= LAST_TURN:
        return None
    return {"run_id": str(log.get("run_id")), "career": log.get("career"), "at": log.get("started") or 0,
            "chara": log.get("chara") or (final or {}).get("name") or "?",
            "rating": int(end["rank_score"]), "grade": end.get("grade") or "", "estimated": not final,
            "full": turns[0] <= FULL_FROM, "habits": habits(log)}


def collect(logs) -> list[dict]:
    """Finished careers, oldest first; a run listed twice counts once (the later one)."""
    by = {}
    for log in logs:
        r = record(log)
        if r:
            by[r["run_id"]] = r
    return sorted(by.values(), key=lambda r: (r["at"], r["career"] or 0))


def _corr(xs, ys) -> float:
    sxx, syy = sum(x * x for x in xs), sum(y * y for y in ys)
    return sum(x * y for x, y in zip(xs, ys)) / (sxx * syy) ** 0.5 if sxx > 1e-9 and syy > 1e-9 else 0.0


def link(rows: list[dict], key: str) -> dict | None:
    """How `key` moves with the rating once each trainee's own average is taken out."""
    groups = defaultdict(list)
    for r in rows:
        if r["full"] and r["habits"].get(key) is not None:
            groups[r["chara"]].append((r["habits"][key], r["rating"]))
    groups = [g for g in groups.values() if len(g) > 1]
    n = sum(map(len, groups))
    if n < MIN_CAREERS:
        return None
    xs, ys, raw = [], [], []
    for g in groups:
        mx, my = _mean([x for x, _ in g]), _mean([y for _, y in g])
        xs.append([x - mx for x, _ in g])
        ys.append([y - my for _, y in g])
        raw += [(y - my, x) for x, y in g]
    flat = [x for g in xs for x in g]
    if all(abs(x) < 1e-9 for x in flat):
        return None                     # always the same: nothing to compare
    r = _corr(flat, [y for g in ys for y in g])
    rng, hits = random.Random(1), 0
    for _ in range(SHUFFLES):
        mixed = [y for g in ys for y in rng.sample(g, len(g))]
        hits += abs(_corr(flat, mixed)) >= abs(r) - 1e-9
    raw.sort()
    half = n // 2
    return {"key": key, "n": n, "trainees": len(groups), "r": round(r, 2), "p": (hits + 1) / (SHUFFLES + 1),
            "worse": _mean([x for _, x in raw[:half]]), "better": _mean([x for _, x in raw[-half:]])}


def links(rows: list[dict]) -> list[dict]:
    return sorted((x for x in (link(rows, k) for k in HABITS) if x), key=lambda x: x["p"])


def verdict(p: float) -> str:
    return "clear link" if p < CLEAR else "possible link" if p < POSSIBLE else "no clear link"


def chart(rows: list[dict]) -> str:
    """Rating per career in order, one dot each, with each dot's career on hover."""
    w, h, left, top, bottom = 760, 230, 56, 12, 26
    lo, hi = min(r["rating"] for r in rows), max(r["rating"] for r in rows)
    lo, hi = (lo // 1000) * 1000, (hi // 1000 + 1) * 1000
    step = max(1000, round((hi - lo) / 4000 + .49) * 1000)
    x = lambda i: left + (w - left - 16) * (i + .5) / len(rows)                     # noqa: E731
    y = lambda v: top + (h - top - bottom) * (hi - v) / (hi - lo)                    # noqa: E731
    out = [f'<svg class="chart" viewBox="0 0 {w} {h}" role="img" aria-label="Final rating of each career, oldest to newest">']
    for v in range(lo, hi + 1, step):
        out.append(f'<line x1="{left}" x2="{w - 8}" y1="{y(v):.1f}" y2="{y(v):.1f}" stroke="currentColor" opacity=".18"/>'
                   f'<text x="{left - 8}" y="{y(v) + 4:.1f}" text-anchor="end" font-size="12" fill="currentColor" opacity=".75">{v:,}</text>')
    pts = " ".join(f"{x(i):.1f},{y(r['rating']):.1f}" for i, r in enumerate(rows))
    out.append(f'<polyline points="{pts}" fill="none" stroke="#4d8dff" stroke-width="1.5" opacity=".45"/>')
    every = max(1, len(rows) // 20)
    for i, r in enumerate(rows):
        tip = html.escape(f"#{r['career']} {r['chara']}: {r['grade']} {r['rating']:,}")
        out.append(f'<circle cx="{x(i):.1f}" cy="{y(r["rating"]):.1f}" r="5" fill="#4d8dff"><title>{tip}</title></circle>')
        if i % every == 0:
            out.append(f'<text x="{x(i):.1f}" y="{h - 8}" text-anchor="middle" font-size="12" fill="currentColor" opacity=".75">#{r["career"]}</text>')
    return "".join(out) + "</svg>"


CHART = "[[chart]]"


def _fmt(v, digits, suffix="") -> str:
    return "–" if v is None else f"{v:,.{digits}f}{suffix}"


def render(rows: list[dict]) -> str:
    """The page as Markdown (CHART marks the chart's place)."""
    L = ["# Past results", ""]
    if not rows:
        return "\n".join(L + ["No finished careers yet. A career counts once its last turn is captured.", ""])
    ratings = [r["rating"] for r in rows]
    best = max(rows, key=lambda r: r["rating"])
    L += [f"{len(rows)} finished career{'s' if len(rows) > 1 else ''}. Average rating **{_mean(ratings):,.0f}**, best "
          f"**{best['rating']:,}** ({best['grade']}, {best['chara']}, career {best['career']}).", ""]
    if any(r["estimated"] for r in rows):
        L += ["Careers marked ≈ had no end screen captured: their rating is the one on turn 78, slightly below the final.", ""]
    if len(rows) > 1:
        L += ["## Rating over time", "", CHART, ""]
    by = defaultdict(list)
    for r in rows:
        by[r["chara"]].append(r)
    L += ["## By trainee", "", "| trainee | careers | best | average | latest | latest vs earlier average |",
          "|---|---:|---:|---:|---:|---:|"]
    for name, rs in sorted(by.items(), key=lambda kv: (-len(kv[1]), kv[0])):
        last, before = rs[-1], [r["rating"] for r in rs[:-1]]
        top = max(rs, key=lambda r: r["rating"])
        L.append(f"| {name.replace('|', '/')} | {len(rs)} | {top['grade']} {top['rating']:,} | {_mean([r['rating'] for r in rs]):,.0f} | "
                 f"{'≈' if last['estimated'] else ''}{last['rating']:,} | "
                 f"{f'{last['rating'] - _mean(before):+,.0f}' if before else '–'} |")
    L += ["", "## What your better careers had in common", ""]
    found = links(rows)
    if not found:
        return "\n".join(L + [f"Not enough careers yet. This needs at least {MIN_CAREERS} complete careers from trainees you "
                              "have raised more than once.", ""])
    named = [x for x in found if x["p"] < POSSIBLE]
    L += [f"Based on {max(x['n'] for x in found)} careers. Each one is compared with your average for the same trainee, "
          "so a strong trainee doesn't skew the result.", ""]
    if named:
        for x in named:
            label, digits, suffix = HABITS[x["key"]]
            L.append(f"- **{label}** ({verdict(x['p'])}): {_fmt(x['better'], digits, suffix)} in your better careers, "
                     f"{_fmt(x['worse'], digits, suffix)} in the others.")
    else:
        L.append("- Nothing stands out yet: every difference below could easily be luck.")
    L += ["", "| measure | better careers | other careers | link to rating | how sure |", "|---|---:|---:|---:|---|"]
    for x in found:
        label, digits, suffix = HABITS[x["key"]]
        L.append(f"| {label} | {_fmt(x['better'], digits, suffix)} | {_fmt(x['worse'], digits, suffix)} | {x['r']:+.2f} | "
                 f"{verdict(x['p'])} |")
    L += ["", "**How to read this:** the link runs from -1 to +1, and 0 means no link. A link doesn't prove it "
          f"caused the result, and with {len(found)} measures tested, one \"possible link\" can appear by luck. "
          "Your deck, parents and luck aren't accounted for.", ""]
    return "\n".join(L)


def to_html(md: str, rows: list[dict]) -> str:
    from .report import md_to_html
    return md_to_html(md, "Past results").replace(f"<p>{CHART}</p>", chart(rows) if len(rows) > 1 else "").replace(
        "</style>", ".chart{width:100%;max-width:900px;height:auto}</style>", 1)


def started(ns: int) -> float:
    """Capture file stamps are nanoseconds since 1970."""
    return round(ns / 1e9, 3) if ns else 0
