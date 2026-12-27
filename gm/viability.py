"""A small goal check from the same projections, shop and preset shown in the advisor."""
from __future__ import annotations

from . import rating, targets
from .skill_targets import rolls_left
from .state import APTITUDE_LETTERS, STATS

STYLES = {"nige": "Front Runner", "senko": "Pace Chaser", "sashi": "Late Surger", "oikomi": "End Closer"}
DISTANCES = {"short": "Sprint", "mile": "Mile", "middle": "Medium", "long": "Long"}


def roster_best(plan, roster):
    """Most distinct preset whites on a single saved veteran, before enhancements."""
    keys = set(plan.get("must") or ()) | set(plan.get("nice") or ())
    if not keys:
        return None
    return max((len(keys.intersection(f["factor_id"] // 100 - 20000 for f in v["factor_info_array"]))
                for v in roster if v.get("factor_info_array")), default=None)


def _row(label, text, level="info"):
    return dict(label=label, text=text, level=level)


def _stats(state, model, projected):
    desired = {s: n for s, n in model.targets.stats.items() if n > 0}
    short = {s: n - projected[s] for s, n in desired.items() if projected[s] < n}
    if not desired:
        return None
    if all(state.stats.get(s, 0) >= n for s, n in desired.items()):
        text, level = "All targets met", "met"
    elif not short:
        text, level = "On pace for all targets", "estimate"
    else:
        text = ("After ending gains" if state.final_phase else "Projected shortfall") + " · " + " · ".join(
            f"{s.title()} −{n}" for s, n in sorted(short.items(), key=lambda p: -p[1]))
        level = "watch"
    if model.targets.clamped:
        text += " · Capped " + ", ".join(s.title() for s in model.targets.clamped)
    return _row("Stats", text, level)


def _priority(shop):
    tracked = shop.get("targets")
    if not tracked:
        return None
    rows = [r for r in tracked["rows"] if r["priority"] in ("must", "watch")]
    if not rows and not tracked["unmapped"]:
        return None
    by = {o["id"]: o for o in shop["options"]}
    excluded = set(shop["excluded"])
    plan = set() if shop["short"] else {i for o in shop["plan"] for i in [o["id"], *o["needs"]]}
    learned = sum(r["status"] == "learned" for r in rows)
    parts = [f"{learned}/{len(rows)} learned"] if rows else []
    groups = {"missing": [], "excluded": [], "in shop": [], "on goal list": []}
    for r in rows:
        if r["status"] == "learned":
            continue
        sid = r["id"]
        reason = ("missing" if r["status"] == "missing" else
                  "excluded" if sid in excluded or excluded.intersection(by.get(sid, {}).get("needs", ())) else
                  "on goal list" if sid in plan else "in shop")
        groups[reason].append(r["name"])
    parts.extend(f"{len(names)} {reason}" for reason, names in groups.items() if names)
    if tracked["unmapped"]:
        parts.append(f"{tracked['unmapped']} unrecognized")
    if groups["missing"]:
        parts.append(", ".join(groups["missing"][:2]) + ("…" if len(groups["missing"]) > 2 else ""))
    level = "watch" if groups["missing"] or groups["excluded"] else "info"
    if level == "info" and learned == len(rows) and not tracked["unmapped"]:
        level = "met"
    return _row("Priority skills", " · ".join(parts), level)


def _parent(shop, cfg):
    parent = shop.get("parent")
    if not parent or not parent["preset"] or shop["short"]:
        return None
    counts = parent["sparks"]["parent"]
    text = f"Parent list · ~{counts['must'] + counts['nice']:.2f} target sparks"
    if (cfg.get("parent_goal") or {}).get("must"):
        text += f" · {counts['any_must']:.0%} chance of a must-have"
    best = (cfg.get("parent_goal") or {}).get("roster_best")
    if best is not None:
        text += f" · Veteran best {best} before enhancements"
    if not parent["complete"]:
        text += " · Parent data incomplete"
    return _row(parent["preset"], text, "estimate")


def _tt_fit(state, model, projected):
    g = model.targets.goal
    if (g.kind == "tt" or state.turn < 55 or rolls_left(state) or not (model.cfg.get("goal") or {}).get("tt")
            or any(state.aptitudes.get(key, 0) < 7 for key in (g.distance, g.style, g.ground or "turf"))):
        return None
    entry = {"goal": dict(type="tt", distance=g.distance, style=g.style, event=None)}
    other = targets.targets_from_entry(state, model.cfg, entry, "config", "", None)
    if all(projected[s] >= other.stats[s] for s in STATS):
        return _row("Team Trials", "Also on pace for this distance and style’s Team Trials stat targets", "estimate")


def assess(state, model, shop):
    if not model or not model.targets.goal or state.race_result:
        return None
    goal = model.targets.goal
    distance = DISTANCES.get(goal.distance, goal.distance)
    label = (goal.event or goal.kind).upper()
    if goal.variant:
        label += " " + goal.variant
    title = f"{label} · {distance} · {STYLES.get(goal.style, goal.style)}"
    projected = rating.ending_stats(state) if state.final_phase else {
        s: min(state.cap(s), line.projected) for s, line in model.lines.items()}
    if not all(s in projected for s in STATS):
        return None
    rows = [_stats(state, model, projected)]
    grade = APTITUDE_LETTERS.get(state.aptitudes.get(goal.distance))
    if grade and goal.kind in ("cm", "loh"):
        left = rolls_left(state)
        if grade == "S":
            rows.append(_row(distance + " S", "Reached", "met"))
        elif left:
            rows.append(_row(distance + " S", f"Currently {grade} · {left} inspiration{'s' if left != 1 else ''} left"))
        else:
            rows.append(_row(distance + " S", f"Still {grade} · no inspirations left", "watch"))
    alert = None
    if shop:
        rows.append(_priority(shop))
        if shop["short"]:
            rows.append(_row("Skill budget", f"Required list exceeds projected SP by {shop['short']}", "watch"))
        for e in shop["evolutions"]:
            if not e["unlocked"]:
                continue
            check = e["check"]
            status = check["status"]
            level = {"ready": "met", "plan": "estimate", "closed": "watch",
                     "now": "urgent", "next": "urgent", "event": "urgent"}.get(status, "info")
            text = check["note"] or {"ready": "Ready to evolve", "unknown": "Progress unconfirmed"}.get(status)
            rows.append(_row(e["name"], text, level))
            if status == "event":
                alert = dict(when="now", name=e["name"], text=text, brief=check["brief"])
            elif (status in ("now", "next") and not state.event
                  and (not alert or status == "now" and alert["when"] == "next")):
                alert = dict(when=status, name=e["name"], text=text, brief=check["brief"])
        rows.append(_parent(shop, model.cfg))
    rows.append(_tt_fit(state, model, projected))
    return dict(title=title, rows=[r for r in rows if r], alert=alert)
