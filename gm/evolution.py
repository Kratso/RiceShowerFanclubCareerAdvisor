"""Deadline checks for the English Grand Masters career.

Packet counters decide what has actually been earned. The calendar can rule
out a route or flag a last entry, but it cannot predict a win or a story event.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from . import calendar as cal, rating, skills
from .events import clean
from .races import ENDING_STATS_ALL
from .targets import TRACK_IDS, distance_category


@dataclass(frozen=True)
class Route:
    status: str
    note: str = ""
    brief: str = ""


def _window(turn, slots, needed, label, *, brief="", calendar_only=False):
    """Count distinct commands, even when two qualifying races share a date."""
    days = sorted(set(slots))
    if len(days) < needed:
        # Broad race counts may include automatic scenario races. Don't call
        # them impossible based on the optional race schedule alone.
        if calendar_only:
            return Route("unknown", "Too few scheduled races · " + label)
        return Route("closed", "Too few eligible dates · " + label)
    deadline = days[-needed]
    if deadline == turn:
        return Route("now", ("Last scheduled chance" if calendar_only else "Last chance") + " · " + label,
                     brief or label)
    if deadline == turn + 1:
        return Route("next", f"T{deadline} · " + label, brief or label)
    return Route("open", f"By T{deadline} · " + label)


def _course(m, pid):
    return m.program_course.get(m.program_base.get(pid, pid)) or m.program_course.get(pid)


def _schedule(state, m):
    """Prefer live offers and fixed route objectives to a generic race calendar."""
    for turn, races in m.career_calendar().items():
        if not state.turn <= turn <= cal.SWBC_TURN:
            continue
        if turn in state.objective_programs:
            races = [state.objective_programs[turn]]
        elif turn == state.turn:
            if state.commands and not any(c.enabled and c.kind == "race" for c in state.commands):
                continue
            races = state.races_on_offer or races
            races = [p for p in races if state.fans >= m.required_fans(p)]
        for pid in races:
            course, info = _course(m, pid), m.career_program(pid)
            if course and info:
                yield turn, pid, course, info[3]


def _named_races(c, state, m, schedule, names):
    text = c.text
    twice = text.endswith(" 2 years in a row")
    verb = "Run in" if text.startswith("Run ") else "Place top 2 in" if text.startswith("Place ") else "Win"
    names = names.removesuffix(" 2 years in a row")
    names = re.sub(r" (?:\((?:Classic|Senior) Year\)|in classic year)$", "", names)
    races = re.split(r", (?:and )?| and ", names.replace("Japanese Derby", "Tokyo Yushun (Japanese Derby)"))
    if c.total != len(races) * (2 if twice else 1):
        return Route("unknown")
    if not set(races) <= {course[0] for course in m.program_course.values()}:
        return Route("unknown")
    # For a series, winning the same event twice cannot replace another leg.
    # Only use history to identify a missing leg when it agrees with the counter.
    won = set()
    for t, pid, rank in state.race_results:
        course = _course(m, pid)
        if course and course[0] in races and (verb == "Run in" or rank == 1 or (verb.startswith("Place") and rank == 2)):
            won.add((t, course[0]))
    if len(races) > 1 and len(won) != c.current:
        return Route("unknown")
    windows = []
    for name in races:
        done = c.current if len(races) == 1 else sum(n == name for _, n in won)
        needed = (2 if twice else 1) - done
        if needed > 0:
            days = [t for t, _, course, _ in schedule if course[0] == name]
            label = f"{verb} the {name}" if len(races) > 1 else text
            windows.append(_window(state.turn, days, needed, label, brief=f"{verb} {name}"))
    return _urgent(windows)


def _race_route(c, state, m, schedule):
    text = c.text
    if not m.program_course or not m.program_info or "Career event" in text:
        return Route("unknown")
    if "classic year" in text.lower():
        schedule = [row for row in schedule if cal.year(row[0]) == 2]
    elif "senior year" in text.lower():
        schedule = [row for row in schedule if cal.year(row[0]) == 3]
    named = re.fullmatch(r"(?:Win (?:both )?|Run in |Place top 2 in )the (.+)", text)
    if named:
        return _named_races(c, state, m, schedule, named[1])
    if not re.match(r"(?:Win (?:at least \d+ |a sprint)|Place top 2 in (?:at least \d+ )?graded)", text):
        return Route("unknown")
    grade = 100 if "G1" in text else 200 if "G2" in text else 300 if "graded" in text else 999
    dist = next((v for k, v in (("sprint", "short"), ("mile", "mile"), ("medium", "middle"), ("long", "long"))
                 if " " + k + " " in text), None)
    ground = 2 if " dirt " in text else 1 if " turf " in text else None
    track = re.search(r"at (\w+) Racecourse", text)
    days = []
    for t, pid, (_, length, surface, _), g in schedule:
        if g > grade or (dist and distance_category(length) != dist) or (ground and surface != ground):
            continue
        if "1,600-meter" in text and length != 1600:
            continue
        if track:
            course = m.course_sets.get(m.program_course_set.get(m.program_base.get(pid, pid)))
            if not course:
                return Route("unknown")
            if course[0] != TRACK_IDS.get(track[1].lower()):
                continue
        days.append(t)
    return _window(state.turn, days, c.total - c.current, f"{text} ({c.current}/{c.total})",
                   brief=f"Race goal {c.current}/{c.total}", calendar_only=True)


def _urgent(routes):
    order = ("closed", "event", "now", "next", "open", "unknown", "plan")
    return min(routes, key=lambda r: order.index(r.status), default=Route("unknown"))


def _condition(c, state, m, schedule, held, planned, final_stats):
    if c.total <= 0:
        return Route("unknown")
    text = c.text
    if "Career event" in text:
        # A quoted answer may precede the event title. Match only quoted
        # titles after "Career event", and only on a real trainee choice.
        event = state.event
        titles = [s.rstrip(",") for s in re.findall(r'"([^"]+)"', clean(text).partition("Career event")[2])]
        if event and event.is_choice and not event.support_card_id and event.name in titles:
            return Route("event", clean(text), "Story choice")
        return Route("unknown", clean(text))
    if text.startswith(("Win ", "Run in ", "Place ")):
        return _race_route(c, state, m, schedule)
    if skills.counts_toward(text, 0, m) is not None:
        # Count the change in qualifying skills, not purchases. An upgrade
        # from a qualifying white to a qualifying gold is still just one.
        delta = sum(bool(skills.counts_toward(text, s, m)) for s in planned - held)
        delta -= sum(bool(skills.counts_toward(text, s, m)) for s in held - planned)
        if c.current + delta >= c.total:
            return Route("plan", "Covered by goal list")
        return Route("now" if state.final_phase else "open",
                     ("Final shop · " if state.final_phase else "") + f"{text} ({c.current}/{c.total})",
                     f"Skill goal {c.current}/{c.total}")
    stat = re.fullmatch(r"Attain at least [\d,]+ (Speed|Stamina|Power|Guts|Wit)", text)
    if stat:
        key = stat[1].lower()
        if state.cap(key) < c.total:
            return Route("closed", f"{stat[1]} cap below {c.total}")
        if state.final_phase:
            if final_stats.get(key, 0) >= c.total:
                return Route("plan", "Covered by ending gains")
            return Route("closed", f"{stat[1]} below {c.total} after ending gains")
        if state.turn >= cal.GM_TURN - 2 and rating.gain_to(c.current, ENDING_STATS_ALL, state.cap(key)) >= c.total:
            return Route("plan", "Likely from ending gains · " + text)
        if state.turn >= cal.GM_TURN:
            return Route("unknown", "Check after the final · " + text)
        if state.turn >= cal.GM_TURN - 2:
            return Route("now" if state.turn == cal.GM_TURN - 1 else "next",
                         f"Last training T{cal.GM_TURN - 1} · {stat[1]} {c.current}/{c.total} before final rewards",
                         "Train " + stat[1])
        return Route("open", text)
    if text.startswith(("Rest at least ", "Go for recreation ", "Go for Rest & Recreation ")):
        days = [t for t in range(state.turn, cal.GM_TURN) if t not in state.objective_turns
                and ("summer camp" not in text or cal.is_summer(t))]
        return _window(state.turn, days, c.total - c.current, text, brief=text.split(" at least")[0])
    if text.startswith("Earn at least ") and text.endswith(" fans") and state.turn <= cal.SWBC_TURN:
        days = [t for t, *_ in schedule if t not in state.objective_turns]
        if days and max(days) <= state.turn + 1:
            return Route("now" if max(days) == state.turn else "next",
                         f"Last optional race T{max(days)} · {c.total - c.current:,} fans short before rewards",
                         "Last race for fans")
    return Route("unknown", text)


def assess(state, shop, m):
    """One summary per evolution. Every group is required, routes within it are alternatives."""
    if not shop.evolutions:
        return []
    held = rating.held_skills(state)
    ids = [o.id for o in shop.end_plan] if shop.reserved <= shop.sp_end else []
    planned = set(rating.with_purchase(held, ids, m))
    final_stats = rating.ending_stats(state)
    schedule = list(_schedule(state, m)) if any(
        c.text.startswith(("Win ", "Run in ", "Place ", "Earn at least ")) and not c.met
        for e in shop.evolutions if e.unlocked for g in e.groups if not any(c.met for c in g) for c in g
    ) else []
    result = []
    for evo in shop.evolutions:
        if not evo.unlocked or evo.ready:
            result.append(Route("ready" if evo.ready else "locked"))
            continue
        groups = []
        for group in evo.groups:
            if any(c.met for c in group):
                continue
            routes = [_condition(c, state, m, schedule, held.keys(), planned, final_stats) for c in group]
            possible = [r for r in routes if r.status != "closed"]
            if planned_route := next((r for r in possible if r.status == "plan"), None):
                groups.append(planned_route)
            elif len(possible) > 1 and any(r.status in ("now", "next", "event") for r in possible):
                # Multiple paths left. Show the deadline for that path without
                # claiming the whole evolution will be lost.
                urgent = _urgent(possible)
                groups.append(Route(urgent.status, urgent.note + " · one of several routes", urgent.brief))
            else:
                groups.append(_urgent(possible or routes))
        if evo.base and not evo.base_owned:
            if evo.base in planned:
                groups.append(Route("plan", "Covered by goal list"))
            else:
                base = next((o for o in shop.options if o.id == evo.base), None)
                note = f"Buy {evo.base_name}"
                if base and (base.id in shop.rules.excluded or shop.rules.excluded.intersection(base.needs)):
                    note = f"{evo.base_name} excluded"
                elif base and (base.total or base.price) > shop.sp_end:
                    note = f"{evo.base_name} needs {(base.total or base.price) - shop.sp_end} more SP"
                elif not base:
                    note = f"Check availability of {evo.base_name}"
                groups.append(Route("now" if state.final_phase else "open",
                                    ("Final shop · " if state.final_phase else "") + note, evo.base_name))
        result.append(_urgent(groups))
    return result
