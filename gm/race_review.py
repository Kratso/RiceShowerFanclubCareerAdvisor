"""Per-gate race diagnostics. Only observations and estimates from the local replay."""

from . import activation

RUSH = {1: "Late", 2: "Pace", 3: "Front", 4: "Boost"}
COMPETITION = {4: "spot", 5: "duel", 6: "charged"}
CONDITIONS = {"track_id": "track", "rotation": "direction", "ground_type": "surface",
              "distance_type": "distance", "is_basis_distance": "distance", "season": "season",
              "weather": "weather", "ground_condition": "track condition", "running_style": "style"}


def race_conditions(start, course):
    """Keep unknown weather, season and going out of the eligibility check."""
    ctx = activation.race_context(course, 0, 0, 0) if course else {}
    for key in ("season", "weather", "ground_condition"):
        value = start.get(key)
        if type(value) is int and value > 0:
            ctx[key] = value
        else:
            ctx.pop(key, None)
    return ctx


def _mismatch(sid, context, master):
    # Only flag passive skills with a fully represented trigger. Unique skills
    # and secondary triggers can fire when the first condition does not hold.
    meta = getattr(master, "skill_meta", {}).get(sid)
    trigger = getattr(master, "skill_trigger", {}).get(sid)
    if not trigger or not meta or meta.category != 0 or meta.condition != trigger[1].strip():
        return None
    if not activation.eligible(sid, context, master):
        return next((CONDITIONS[k] for k, v in context.items()
                     if not activation.eligible(sid, {k: v}, master)), None)
    return None


def _equipped(horse):
    rows = horse.get("skill_array")
    if not isinstance(rows, list):
        return None
    ids = {}
    for row in rows:
        sid = row.get("skill_id") if isinstance(row, dict) else None
        if type(sid) is not int or sid <= 0:
            return None
        ids[sid] = None
    return ids.keys()


def _spurt(runner, gate, frames, distance):
    """Interpolate HP at the result's recorded distance, independent of the final sixth."""
    start = runner["spurt"]
    if not start or (distance and start > distance):
        return None
    for a, b in zip(frames, frames[1:]):
        x, y = a[gate][0], b[gate][0]
        if x < start <= y:
            part = (start - x) / (y - x)
            when = a[0] + part * (b[0] - a[0])
            if when > runner["finish"]:
                return None
            initial = frames[0][gate][2]
            hp = a[gate][2] + part * (b[gate][2] - a[gate][2])
            info = dict(at=when, hp=round(hp) if initial else None,
                        percent=round(100 * hp / initial) if initial else None)
            if distance and start >= distance * 2 / 3 - 1:
                info.update(earliest=round(distance * 2 / 3, 2),
                            delay=max(0, round(start - distance * 2 / 3, 1)))
            return info
    return None


def _intervals(index, runner, frames, samples, moments):
    """Give each sample half of each neighbouring interval, clipped at the finish.

    Seek to the first positive sample, not the estimated edge. A change of blocker
    or rush mode starts a new moment without double-counting the elapsed time.
    """
    active = {}
    totals = {"blocked": 0., "rushed": 0.}
    count = len(frames[0]) - 1
    finish = runner["finish"]
    for k, row in enumerate(frames):
        t = row[0]
        if t >= finish:
            break
        left = (frames[k - 1][0] + t) / 2 if k else t
        right = (frames[k + 1][0] + t) / 2 if k + 1 < len(frames) else t
        right = min(right, finish)
        rush, block = samples[k][index]
        flags = {}
        # A zero-filled frame tail alone isn't evidence that gate 1 blocked
        # everyone at the start. The named runner must actually be ahead.
        if 0 <= block < count and row[block + 1][0] > row[index + 1][0]:
            flags["blocked"] = {"source": block}
        if rush in RUSH:
            flags["rushed"] = {"mode": RUSH[rush]}
        if not row[index + 1][2] and frames[0][index + 1][2]:
            flags["empty"] = {}
        for kind in active.keys() - flags.keys():
            del active[kind]
        for kind, attrs in flags.items():
            previous = active.get(kind)
            if previous is None or any(previous[key] != v for key, v in attrs.items()):
                active[kind] = dict(kind=kind, at=t, seconds=0., **attrs)
                moments.append(active[kind])
            active[kind]["until"] = right
            active[kind]["seconds"] += right - left
            if kind in totals:
                totals[kind] += right - left
    for moment in moments:
        moment["seconds"] = round(moment["seconds"], 2)
    return {k: round(v, 2) for k, v in totals.items()}


def build_reviews(runners, gates, frames, samples, records, distance, master, context):
    """Attach summaries and extra moments, keeping the playback event list intact."""
    count = len(runners)
    events = []
    fired = [set() for _ in runners]
    timeline = [[] for _ in runners]
    for i, runner in enumerate(runners):
        moments = timeline[i]
        review = _intervals(i, runner, frames, samples, moments)
        spurt = _spurt(runner, i + 1, frames, distance)
        if spurt:
            moments.append(dict(kind="spurt", at=spurt["at"]))
        runner["review"] = dict(**review, spurt=spurt, moments=moments)

    # Six-parameter Global skill records accompany one competition entry per
    # participant (including gate index 0). Older five-parameter logs used masks.
    widths = {len(p) for _, kind, p in records if kind == 3}
    have_targets = bool(widths) and min(widths) >= 5
    for when, kind, params in records:
        if kind in COMPETITION and len(params) == 1:
            value = params[0]
            if widths == {5} and kind in (4, 5):
                if 0 < value < 1 << count:
                    for i in range(count):
                        if value & (1 << i):
                            timeline[i].append(dict(at=when, kind=COMPETITION[kind]))
            elif 0 <= value < count:
                timeline[value].append(dict(at=when, kind=COMPETITION[kind]))
        if kind != 3 or len(params) < 2:
            continue
        i, sid = params[:2]
        if not 0 <= i < count or sid <= 0:
            continue
        name = master.skill_names.get(sid) or f"Skill {sid}"
        events.append([when, i, name])
        fired[i].add(sid)
        # Some multi-effect skills only record their self effect. Never fill in
        # missing targets by guessing from race positions or skill descriptions.
        if len(params) < 5 or not 0 < params[4] < 1 << count:
            continue
        others = params[4] & ~(1 << i)
        if not others:
            continue
        meta = getattr(master, "skill_meta", {}).get(sid)
        effect = "debuff" if meta and any(t > 1 for _, t in meta.abilities) else "target"
        for target in range(count):
            if others & (1 << target):
                timeline[target].append(dict(at=when, kind=effect, source=i, name=name))

    for i, runner in enumerate(runners):
        review = runner["review"]
        horse = gates.get(i + 1, {})
        equipped = _equipped(horse)
        # An absent or contradictory roster cannot establish what failed to fire.
        known = equipped is not None and fired[i].issubset(equipped)
        inactive = [] if known else None
        if known:
            conditions = context.copy()
            if horse.get("running_style") in (1, 2, 3, 4):
                conditions["running_style"] = horse["running_style"]
            for sid in equipped:
                if sid in fired[i]:
                    continue
                reason = _mismatch(sid, conditions, master)
                if reason:
                    review.setdefault("mismatches", {})[str(len(inactive))] = reason
                inactive.append(master.skill_names.get(sid) or f"Skill {sid}")
        moments = timeline[i]
        moments.sort(key=lambda m: m["at"])
        review.update(activated=len(fired[i]), equipped=len(equipped) if known else None,
                      inactive=inactive,
                      debuffs=sum(m["kind"] == "debuff" for m in moments) if have_targets else None,
                      targets=sum(m["kind"] == "target" for m in moments))
    return sorted(events)
