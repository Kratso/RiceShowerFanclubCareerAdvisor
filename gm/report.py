"""Milestone 9: the post-run report. Every decision screen of a career, in order, with what
the advisor recommended, what the player picked and the value lost.

    from gm import report, runlog
    files = runlog.CaptureFiles(folder)
    starts = {}
    careers = report.careers_in(files.responses(), starts=starts)
    rollup = report.build_archive(files, cfg, careers, starts)

`build` runs the four gm.runlog walkers (main turns, events, races/continues, skills/evolutions)
once over the packets, turns every record into a `Screen`, and groups the screens per career
(`run_id`, in the order the careers were first seen). Value lost is the advisor's top score minus
the score of the player's option, in the units of that screen's scorer: main turns and events
share the turn scorer's units, races use gm.racelist values, the final skill buy gm.skills
values. Under NEAR_TIE (5) points a disagreement is a near-tie, not a miss.

`render_career` / `render_index` write Markdown; `md_to_html` turns it into a plain page for
the panel (/report). The numbers per screen type are the compare tools' numbers: `check`
returns them in the tools' own words so a test (and the CLI's --check) can hold them equal.
"""
from __future__ import annotations

import html
import re
import time
from collections import Counter, defaultdict
from dataclasses import dataclass, field

from . import runlog
from .runlog import NEAR_TIE

KINDS = ("turn", "event", "race", "continue", "buy", "final_buy", "evolution")
KIND_LABEL = {"turn": "Main turn", "event": "Event", "race": "Race entry", "continue": "Continue",
              "buy": "Skill buy", "final_buy": "Final skill buy", "evolution": "Evolution"}
SCORED = ("turn", "event", "race")          # value lost in scorer units (summed into the career total)
MARK = {"followed": "✓", "near_tie": "≈", "miss": "✗", "unscored": "?", "no_choice": "·"}


@dataclass
class Option:
    label: str
    score: float | None = None
    reasons: list[str] = field(default_factory=list)
    breakdown: dict[str, float] = field(default_factory=dict)


@dataclass
class Screen:
    kind: str
    run_id: str
    ns: int
    turn: int
    title: str                      # "Main turn", the event's name, the race's name ...
    top: Option | None              # the advisor's pick
    runner: Option | None           # the advisor's second pick
    player: str                     # what the player picked
    player_option: Option | None    # the player's pick as the advisor scored it (None: not on its list)
    status: str                     # followed | near_tie | miss | unscored | no_choice
    lost: float | None = None       # top score − the player's option score
    note: str = ""
    state: dict | None = None       # state_json: energy, mood and fail chances when it was decided
    purchases: list[dict] | None = None  # mid-career skill IDs and the two recommendations at purchase time

    @property
    def drivers(self) -> dict[str, float]:
        """Score components behind the gap: top's breakdown − the player's option's."""
        if self.top is None or self.player_option is None:
            return {}
        keys = set(self.top.breakdown) | set(self.player_option.breakdown)
        d = {k: round(self.top.breakdown.get(k, 0) - self.player_option.breakdown.get(k, 0), 1) for k in keys}
        return {k: v for k, v in sorted(d.items(), key=lambda kv: -abs(kv[1])) if v}


def state_json(st) -> dict | None:
    """What the trainee was like at the decision. `fail` = the fail chance the game showed per
    training (0..1, before any Wisdom was absorbed); mood 1 (awful) .. 5 (great)."""
    if st is None:
        return None
    return {"energy": st.energy, "max_energy": st.max_energy, "mood": st.mood,
            "fail": {c.id: round(c.fail_rate, 2) for c in st.commands if c.kind == "train" and c.enabled}}


def status_of(followed: bool, lost: float | None) -> str:
    if followed:
        return "followed"
    if lost is not None and lost < NEAR_TIE:
        return "near_tie"
    return "miss"


# ---------------------------------------------------------------- records -> screens

def turn_screens(rows: list[runlog.Row]) -> list[Screen]:
    out = []
    for r in rows:
        opts = [Option(lab, sc, (r.reasons[i] if i < len(r.reasons) else []), bd)
                for i, (lab, sc, bd) in enumerate(r.ranked)]
        top = opts[0] if opts else None
        mine = opts[r.player_rank] if r.player_rank is not None else None
        if r.choices <= 1:
            st, lost = "no_choice", None
        elif mine is None:
            st, lost = "unscored", None
        else:
            lost = r.gap
            st = status_of(r.player_rank == 0, lost)
        note = r.absorb_text or ""
        out.append(Screen("turn", r.d.run_id, r.d.ns, r.d.turn, "Main turn", top, opts[1] if len(opts) > 1 else None,
                          r.d.label, mine, st, lost, note, state_json(r.d.state)))
    return out


def event_screens(rows: list[runlog.EventRow]) -> list[Screen]:
    out = []
    for r in rows:
        def opt(c):
            return Option(f"#{c.number} {', '.join(c.effects) or '?'}", c.score, list(c.reasons), dict(c.breakdown))
        scored = [c for c in r.ranked if c.score is not None]
        mine = next((c for c in r.ranked if c.number == r.player), None)
        if r.advisor is None or r.player is None:
            st, lost = "unscored", None
        else:
            lost = None if r.gap is None else round(r.gap, 1)
            st = status_of(r.advisor == r.player, lost)
        out.append(Screen("event", r.run_id, r.ns, r.turn, r.name, opt(scored[0]) if scored else None,
                          opt(scored[1]) if len(scored) > 1 else None,
                          f"#{r.player} {r.effects.get(r.player, '')}" if r.player is not None else "Unknown choice",
                          opt(mine) if mine is not None and mine.score is not None else None, st, lost,
                          f"{r.n} choices, outcomes from {r.source}", state_json(r.state)))
    return out


def _race_name(program: int) -> str:
    from .parse import default_master
    try:
        return (default_master().program_course.get(program) or (f"race {program}",))[0]
    except Exception:           # noqa: BLE001
        return f"race {program}"


def race_screens(records: list) -> list[Screen]:
    out = []
    for x in records:
        if isinstance(x, runlog.ContinueCall):
            word = {True: "retry", False: "accept"}
            out.append(Screen("continue", x.run_id, x.ns, x.turn, "Continue after a loss",
                              Option(word[x.advice[0]], None, [x.advice[1]]), None, word[x.retry], None,
                              "followed" if x.advice[0] == x.retry else "miss", None, x.advice[1], state_json(x.state)))
        elif isinstance(x, runlog.RaceEntry):
            def opt(r):
                return Option(f"{r.name} {r.grade}", round(r.value, 1), list(r.reasons))
            pick = x.pick
            if x.kind != "choice":
                name = pick.name if pick else _race_name(x.program)
                out.append(Screen("race", x.run_id, x.ns, x.turn, "Objective race" if x.kind == "objective" else "Race",
                                  None, None, name, None, "no_choice", None,
                                  "objective race" if x.kind == "objective" else "no optional races listed",
                                  state_json(x.state)))
                continue
            top = opt(x.ranked[0])
            mine = opt(pick) if pick else None
            lost = round(x.ranked[0].value - pick.value, 1) if pick else None
            out.append(Screen("race", x.run_id, x.ns, x.turn, "Race entry", top,
                              opt(x.ranked[1]) if len(x.ranked) > 1 else None,
                              f"{pick.name} {pick.grade}" if pick else str(x.program), mine,
                              status_of(x.ranked[0].program == x.program, lost), lost, state=state_json(x.state)))
    return out


def skill_screens(records: list, cfg: dict) -> list[Screen]:
    from . import skills
    m = skills._m()
    name = lambda s: m.skill_names.get(s, str(s))     # noqa: E731
    out = []
    for x in records:
        if isinstance(x, runlog.MidBuy):
            adv = x.advice
            if adv is None:
                out.append(Screen("buy", x.run_id, x.ns, x.state.turn, "Skill buy", None, None,
                                  ", ".join(name(s) for s in sorted(x.ids)), None, "unscored",
                                  note="Skill advice unavailable", state=state_json(x.state)))
                continue
            top = Option(", ".join(o.name for o in adv.buy_now) or "nothing now", None,
                         [adv.now_why] if adv.now_why else [])
            purchases = [{"id": s, "name": name(s), "buy_now": s in x.now, "in_plan": s in x.plan}
                         for s in sorted(x.ids)]
            labels = [p["name"] + (" (buy now)" if p["buy_now"] else
                                  " (planned for later)" if p["in_plan"] else " (not in plan)") for p in purchases]
            # A player can buy a subset of the immediate recommendations in each transaction.
            st = "followed" if x.ids <= x.now else "miss"
            note = (f"{len(x.ids & x.now)}/{len(x.ids)} recommended now, "
                    f"{len(x.ids & x.plan)}/{len(x.ids)} in the end plan")
            out.append(Screen("buy", x.run_id, x.ns, x.state.turn, "Skill buy", top, None,
                              ", ".join(labels), None, st, None, note, state_json(x.state), purchases))
        elif isinstance(x, runlog.FinalBuy):
            st_ = x.state
            vals = {o.id: o.value for o in skills.options(st_, cfg, m)}
            adv = {o.id for o in x.advisor}
            av = round(sum(o.value for o in x.advisor), 1)
            pv = round(sum(vals.get(s, 0) for s in x.bought), 1)
            lost = round(av - pv, 1)
            only_p = sorted(x.bought - adv)
            only_a = sorted(adv - x.bought)
            top = Option(", ".join(o.name for o in x.advisor), av, [f"{len(adv)} skills for {st_.skill_pts} SP"])
            mine = Option(", ".join(name(s) for s in sorted(x.bought)), pv)
            notes = [f"{len(adv & x.bought)}/{len(x.bought)} of the player's skills in the advisor's {len(adv)}"]
            if only_p:
                notes.append("player only: " + ", ".join(f"{name(s)} ({vals.get(s, 0):.0f})" for s in only_p))
            if only_a:
                notes.append("advisor only: " + ", ".join(f"{name(s)} ({vals.get(s, 0):.0f})" for s in only_a))
            out.append(Screen("final_buy", x.run_id, x.ns, st_.turn, "Final skill buy", top, None, mine.label, mine,
                              "followed" if (not only_p and not only_a) or lost <= 0 else status_of(False, lost), lost,
                              "; ".join(notes), state_json(st_)))
        elif isinstance(x, runlog.EvoPick):
            out.append(Screen("evolution", x.run_id, x.ns, x.state.turn, "Evolution",
                              Option(", ".join(name(s) for s in sorted(x.ready)) or "none ready"), None,
                              ", ".join(name(s) for s in sorted(x.picked)), None,
                              "followed" if x.picked == x.ready else "miss", state=state_json(x.state)))
    return out


# ---------------------------------------------------------------- careers

@dataclass
class Career:
    index: int                      # 1-based, in the order careers were first seen
    run_id: str
    chara: str = ""
    first_ns: int = 0
    last_ns: int = 0
    turns: tuple[int, int] = (0, 0)
    screens: list[Screen] = field(default_factory=list)
    final: dict | None = None       # gm.finish.parse_finish of the career's end screen, if captured
    last_chara: dict | None = None  # the last captured turn's chara_info (gm.rating estimates from it)
    milestones: dict[int, dict] = field(default_factory=dict)   # gm.results.CHECKPOINTS turn -> totals
    database: bool = True           # master.mdb was read when the report was made
    database_problem: str = ""      # why not (Master.problem)
    estimate: dict | None = None    # without an end screen: {"turn", "rank_score", "grade"} from last_chara
    archived: bool = False          # only the saved decisions and replay boundaries remain

    @property
    def slug(self) -> str:
        return f"career-{self.index:02d}-{self.run_id}"

    def of(self, kind: str) -> list[Screen]:
        return [s for s in self.screens if s.kind == kind]


def careers_in(packets, *, starts: dict[int, str] | None = None, archived: dict | None = None) -> list[Career]:
    """Discover careers and optionally mark each change of run for selective replay."""
    from .finish import parse_finish
    from .parse import default_master, parse_response
    from .results import CHECKPOINTS, milestone
    from .bursts import BurstHistory
    bursts = BurstHistory()
    master = default_master()
    seen: dict[str, Career] = {}
    finals: dict[str, dict] = {}
    # A cleaned career still occupies a number and separates neighboring runs.
    # A shared replay or roster packet can survive even if all its turns are gone.
    archived = archived or {}
    boundaries = sorted((ns, run) for run, item in archived.items() for ns in item["starts"])
    if starts is not None:
        starts.update(boundaries)
    remaining = iter(boundaries)
    boundary = next(remaining, None)
    current = ""
    for pk in packets:
        if pk.kind != "R":
            continue
        body = pk.data.get("data", pk.data) if isinstance(pk.data, dict) else None
        if not isinstance(body, dict):
            continue
        if "single_mode_finish_common" in body:
            try:
                fin = parse_finish(pk.data, master)
            except Exception:   # noqa: BLE001
                fin = None
            if fin and fin["run_id"]:
                finals[fin["run_id"]] = fin
            continue
        try:
            st = parse_response(pk.data, master)
        except Exception:       # noqa: BLE001
            st = None
        if st is None or st.run_id in archived:
            continue
        bursts.observe(st)
        while boundary and boundary[0] <= pk.ns:
            current = boundary[1]
            boundary = next(remaining, None)
        if starts is not None and st.run_id != current:
            current = starts[pk.ns] = st.run_id
        if not st.run_id:
            continue
        c = seen.get(st.run_id)
        if c is None:
            c = seen[st.run_id] = Career(len(seen) + 1, st.run_id, st.chara_name, pk.ns, pk.ns, (st.turn, st.turn))
        c.last_ns = pk.ns
        c.turns = (min(c.turns[0], st.turn), max(c.turns[1], st.turn))
        c.chara = c.chara or st.chara_name
        for t in CHECKPOINTS:
            if t <= st.turn < t + 3 and t not in c.milestones:
                c.milestones[t] = milestone(st)
                if st.turn != t:
                    c.milestones[t]["wisdoms"] = None
        ci = body.get("chara_info")
        if isinstance(ci, dict) and ci.get("skill_array") is not None and st.turn >= c.turns[1]:
            c.last_chara = {**ci, "turn": st.turn}
    for run_id, fin in finals.items():
        if run_id in seen:
            seen[run_id].final = fin
    for c in seen.values():
        if c.final is None and c.last_chara is not None:
            c.estimate = estimate_final(c.last_chara, master)
    if archived:
        for run, item in archived.items():
            seen[run] = Career(item["career"], run, first_ns=item["starts"][0],
                               last_ns=item["last"], turns=tuple(item["turns"]), archived=True,
                               milestones={int(k): m for k, m in item.get("milestones", {}).items()})
        ordered = sorted(seen.values(), key=lambda c: c.first_ns)
        # Keep the actual saved filenames even if still older raw captures
        # were removed manually outside the app.
        number = 1
        for c in ordered:
            if not c.archived:
                c.index = number
            number = max(number, c.index + 1)
        return ordered
    return list(seen.values())


def estimate_final(chara: dict, master) -> dict | None:
    """The rating the trainee had on its last captured turn (gm.rating), or None without master.mdb."""
    from .finish import grade
    from .rating import estimate, rank_of
    score = estimate(chara, master)
    if score is None:
        return None
    return {"turn": chara.get("turn"), "rank_score": score, "grade": grade(rank_of(score, master)),
            "stats": {name: int(chara.get(k) or 0) for k, name in
                      (("speed", "speed"), ("stamina", "stamina"), ("power", "power"), ("guts", "guts"), ("wiz", "wit"))}}


@dataclass
class Build:
    careers: list[Career]
    turn_rows: list = field(default_factory=list)
    event_rows: list = field(default_factory=list)
    race_records: list = field(default_factory=list)
    skill_records: list = field(default_factory=list)
    skills_unfollowed: int = 0
    totals: dict[str, tuple[int, int]] | None = None  # archive builds discard each career's raw rows


def build(packets, cfg: dict, only: set[str] | None = None, master=None, table=None, *, careers=None) -> Build:
    """Per-career decision logs for every career (or only the run_ids in `only`)."""
    from .events import EventTable
    from .parse import default_master
    master = master or default_master()
    if careers is None:
        careers = careers_in(packets)
    if only is not None:
        careers = [c for c in careers if c.run_id in only]
    b = Build(careers)
    decisions = runlog.turn_decisions(packets, master)
    if only is not None:
        decisions = [d for d in decisions if d.run_id in only]
    b.turn_rows = runlog.evaluate(decisions, cfg)
    b.event_rows = runlog.event_decisions(packets, cfg, table if table is not None else EventTable(), master)
    b.race_records = runlog.race_decisions(packets, cfg)
    if master.skill_meta:
        b.skill_records, b.skills_unfollowed = runlog.skill_decisions(packets, cfg)
    screens = (turn_screens(b.turn_rows) + event_screens(b.event_rows) + race_screens(b.race_records)
               + skill_screens(b.skill_records, cfg))
    by = defaultdict(list)
    for s in screens:
        by[s.run_id].append(s)
    for c in careers:
        c.database, c.database_problem = master.available, master.problem()
        c.screens = sorted(by.get(c.run_id, []), key=lambda s: (s.ns, KINDS.index(s.kind)))
    return b


def build_archive(files: runlog.CaptureFiles, cfg: dict, careers: list[Career], starts: dict[int, str],
                  only: set[str] | None = None) -> Build:
    """Score one selected career at a time. The index needs screens and counts, not RunStates."""
    from .events import EventTable
    from .parse import default_master
    from .results import LAST_TURN
    master = default_master()
    selected = [c for c in careers if not c.archived and (only is None or c.run_id in only)]
    groups = files.by_run(starts, {c.run_id for c in selected})
    table = EventTable()
    out = Build([])
    totals = check(out)
    for c in selected:
        paths = [files.folder / name for name in groups.pop(c.run_id)]
        if only is None and c.turns[0] >= LAST_TURN:
            # Finish-only careers contribute just the skipped-buy count to the full index.
            if master.skill_meta:
                _, skipped = runlog.skill_decisions(runlog.iter_packets(paths), cfg)
                out.skills_unfollowed += skipped
            continue
        out.careers.append(c)
        part = build(runlog.Replay(paths), cfg, {c.run_id}, master=master, table=table, careers=[c])
        out.skills_unfollowed += part.skills_unfollowed
        for key, (hits, count) in check(part).items():
            a, b = totals[key]
            totals[key] = (a + hits, b + count)
        del part
    out.totals = totals
    return out


# ---------------------------------------------------------------- numbers

def agreement(screens: list[Screen]) -> dict:
    """followed / near_tie / miss / unscored / no_choice counts and the value lost."""
    c = Counter(s.status for s in screens)
    lost = [s.lost for s in screens if s.lost is not None and s.status != "followed"]
    judged = c["followed"] + c["near_tie"] + c["miss"]
    return {"screens": len(screens), "judged": judged, **{k: c[k] for k in MARK},
            "lost": round(sum(lost), 1), "max_lost": max(lost, default=0.0)}


def check(b: Build) -> dict[str, tuple[int, int]]:
    """The compare tools' headline numbers, recomputed from the screens (only the careers built)."""
    if b.totals is not None:
        return b.totals
    keep = {c.run_id for c in b.careers}
    sc = [s for c in b.careers for s in c.screens]

    def k(kind):
        return [s for s in sc if s.kind == kind]
    turns = [r for r in b.turn_rows if r.choices > 1 and r.d.run_id in keep]
    ev = [s for s in k("event") if s.status != "unscored"]
    races = [s for s in k("race") if s.status != "no_choice"]
    buys = [x for x in b.skill_records if isinstance(x, runlog.MidBuy) and x.run_id in keep and x.advice is not None]
    fin = [x for x in b.skill_records if isinstance(x, runlog.FinalBuy) and x.run_id in keep]
    return {
        "turn top-1": (sum(1 for r in turns if r.player_rank == 0), len(turns)),
        "turn top-3": (sum(1 for r in turns if r.player_rank is not None and r.player_rank < 3), len(turns)),
        "event advisor = player": (sum(1 for s in ev if s.status == "followed"), len(ev)),
        "event agree or near-tie": (sum(1 for s in ev if s.status in ("followed", "near_tie")), len(ev)),
        "race top-1": (sum(1 for s in races if s.status == "followed"), len(races)),
        "continues": (sum(1 for s in k("continue") if s.status == "followed"), len(k("continue"))),
        "final buys in advisor's list": (sum(len(x.bought & {o.id for o in x.advisor}) for x in fin),
                                         sum(len(x.bought) for x in fin)),
        "mid-run buys recommended now": (sum(len(x.ids & x.now) for x in buys), sum(len(x.ids) for x in buys)),
        "mid-run buys in plan": (sum(len(x.ids & x.plan) for x in buys), sum(len(x.ids) for x in buys)),
        "evolutions": (sum(1 for s in k("evolution") if s.status == "followed"), len(k("evolution"))),
    }


def _opt_json(o: Option | None) -> dict | None:
    return None if o is None else {"label": o.label, "score": o.score, "reasons": o.reasons[:4],
                                   "breakdown": {k: round(v, 1) for k, v in o.breakdown.items()}}


def final_json(f: dict | None) -> dict | None:
    """The final umamusume, without the per-race list (the turn log has the races)."""
    if not f:
        return None
    keep = ("name", "card_id", "grade", "rank", "rank_score", "stats", "caps", "fans", "wins")
    return {**{k: f.get(k) for k in keep}, "skills": [s["name"] for s in f.get("skills") or ()],
            "sparks": [f"{s['name']} {s['stars']}★" for s in f.get("sparks") or ()]}


def final_label(f: dict | None, est: dict | None = None) -> str:
    """`UG6 22,400` (grade and rating); `≈UG4 21,100 (t60)` estimated from the last captured turn;
    – with neither."""
    if f:
        return f"{f['grade']} {f['rank_score']:,}"
    if est:
        return f"≈{est['grade']} {est['rank_score']:,} (t{est['turn']})"
    return "–"


def render_final(f: dict | None, est: dict | None = None) -> list[str]:
    L = ["## Final uma", ""]
    if not f and est:
        st = est["stats"]
        return L + [f"End screen not captured. **Estimated** from turn {est['turn']}: **≈{est['grade']}**, "
                    f"rating **≈{est['rank_score']:,}** (stats and skills of that turn; gains after it, "
                    "such as later races and skill buys, aren't counted"
                    + ("; from turn 78 the final usually lands 130-290 higher, more after a large skill buy"
                       if est["turn"] == 78 else "") + ").", "",
                    "| " + " | ".join(st) + " | total |", "|" + "---:|" * (len(st) + 1),
                    "| " + " | ".join(str(v) for v in st.values()) + f" | {sum(st.values())} |", ""]
    if not f:
        return L + ["Not captured: the career's end screen isn't in the capture "
                    "(still running, or it ended before this report was written).", ""]
    st, caps = f.get("stats") or {}, f.get("caps") or {}
    L.append(f"**{f['name']}** — **{f['grade']}**, rating **{f['rank_score']:,}**; "
             f"{f['fans']:,} fans, {f['wins']} wins, {len(f.get('skills') or ())} skills")
    L += ["", "| " + " | ".join(st) + " | total |", "|" + "---:|" * (len(st) + 1),
          "| " + " | ".join(f"{v}" + (f" / {caps[k]}" if caps.get(k) else "") for k, v in st.items())
          + f" | {sum(st.values())} |", ""]
    sparks = [s for s in f.get("sparks") or () if s["color"] != "white"]
    if sparks:
        L += ["Sparks: " + ", ".join(f"{s['name']} {s['stars']}★ ({s['color']})" for s in sparks), ""]
    return L


def career_json(c: Career, version: str = "") -> dict:
    """The career's decision log as JSON (runs/feedback, for testers to send back): every
    screen with the advisor's pick, the player's pick and the gap, misses first by value lost."""
    from .results import started
    screens = []
    for s in c.screens:
        screens.append({"kind": s.kind, "turn": s.turn, "title": s.title, "status": s.status,
                        "lost": s.lost, "advisor": _opt_json(s.top), "runner_up": _opt_json(s.runner),
                        "player": s.player, "player_option": _opt_json(s.player_option),
                        "drivers": dict(list(s.drivers.items())[:5]), "note": s.note, "state": s.state})
        if s.purchases is not None:
            screens[-1]["purchases"] = s.purchases
    order = {"miss": 0, "near_tie": 1}
    return {
        "app_version": version, "written": time.strftime("%Y-%m-%d %H:%M:%S"),
        "career": c.index, "run_id": c.run_id, "chara": c.chara, "turns": list(c.turns),
        "started": started(c.first_ns), "milestones": {str(t): m for t, m in c.milestones.items()},
        "game_database": c.database,       # false: names and several scores fell back to guesses
        "game_database_problem": c.database_problem,
        "final": final_json(c.final),
        "estimate": c.estimate,
        "agreement": {k: agreement(c.of(k)) for k in KINDS if c.of(k)},
        "differences": sorted([x for x in screens if x["status"] in order],
                              key=lambda x: (order[x["status"]], -(x["lost"] or 0))),
        "screens": screens,
    }


def pct(n: int, d: int) -> str:
    return f"{n}/{d} ({n / d:.0%})" if d else "–"


# ---------------------------------------------------------------- rendering

def _cell(text) -> str:
    return str(text).replace("|", "\\|").replace("\n", " ")


def _opt(o: Option | None, reasons: int = 2) -> str:
    if o is None:
        return "–"
    sc = "" if o.score is None else f" **{o.score:g}**"
    why = "; ".join(o.reasons[:reasons])
    return f"{o.label}{sc}" + (f" — {why}" if why else "")


def _drivers(s: Screen, n: int = 3) -> str:
    return ", ".join(f"{k} {v:+g}" for k, v in list(s.drivers.items())[:n])


def summary_table(screens: list[Screen]) -> list[str]:
    L = ["| screen | screens | judged | followed ✓ | near-tie ≈ | miss ✗ | unscored ? | agreement | ≤5 pts | value lost | largest |",
         "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|"]
    for kind in KINDS:
        ss = [s for s in screens if s.kind == kind]
        if not ss:
            continue
        a = agreement(ss)
        has_lost = kind in SCORED or kind == "final_buy"
        L.append(f"| {KIND_LABEL[kind]} | {a['screens']} | {a['judged']} | {a['followed']} | {a['near_tie']} | "
                 f"{a['miss']} | {a['unscored']} | {pct(a['followed'], a['judged'])} | "
                 f"{pct(a['followed'] + a['near_tie'], a['judged'])} | "
                 f"{a['lost']:g} | {a['max_lost']:g} |" if has_lost else
                 f"| {KIND_LABEL[kind]} | {a['screens']} | {a['judged']} | {a['followed']} | – | {a['miss']} | "
                 f"{a['unscored']} | {pct(a['followed'], a['judged'])} | – | – | – |")
    return L


def misses(screens: list[Screen], n: int = 10) -> list[Screen]:
    return sorted((s for s in screens if s.status == "miss" and s.kind in SCORED and s.lost is not None),
                  key=lambda s: -s.lost)[:n]


def render_career(c: Career, n_careers: int | None = None) -> str:
    sc = c.screens
    scored_lost = [s for s in sc if s.kind in SCORED and s.lost is not None and s.status != "followed"]
    total = round(sum(s.lost for s in scored_lost), 1)
    big = max(scored_lost, key=lambda s: s.lost, default=None)
    name = c.chara or (c.final or {}).get("name") or "trainee"
    L = [f"# Career {c.index}: {name} (run {c.run_id})", "",
         f"Turns {c.turns[0]}–{c.turns[1]} captured; {len(sc)} decision screens. "
         f"✓ followed the advice, ≈ near-tie (under {NEAR_TIE:g} points), ✗ real miss, "
         "? the player's option or the outcomes are unscored, · nothing to choose.", "",
         ]
    if c.database_problem:
        L += [f"**Warning:** {c.database_problem}", ""]
    L += render_final(c.final, c.estimate)
    L += ["## Summary", ""]
    L += summary_table(sc)
    L.append("")
    L.append(f"- Value lost (main turns + events + races, scorer units): **{total:g}**"
             + (f"; largest {big.lost:g} on turn {big.turn} ({KIND_LABEL[big.kind].lower()}: "
                f"`{big.player}` instead of `{big.top.label}`)" if big else ""))
    real = [s for s in sc if s.kind == "turn" and s.status != "no_choice"]
    if real:
        same_action = sum(1 for s in real if s.top and s.top.label.split(" + ")[-1] == s.player.split(" + ")[-1])
        L.append(f"- Main turns, same action ignoring the absorb part: {pct(same_action, len(real))}")
    bought = [p for s in c.of("buy") for p in s.purchases or ()]
    if bought:
        L.append(f"- Of {len(bought)} mid-career skills purchased, {sum(p['buy_now'] for p in bought)} "
                 f"were recommended immediately and {sum(p['in_plan'] for p in bought)} were in the end plan.")
    fb = c.of("final_buy")
    if fb:
        L.append(f"- Final skill buy: {fb[0].note}; value {fb[0].player_option.score:g} vs the advisor's "
                 f"{fb[0].top.score:g} (gm.skills units)")
    L.append("")
    mm = misses(sc)
    if mm:
        L += ["## Biggest misses", ""]
        for s in mm:
            L.append(f"- **t{s.turn} {KIND_LABEL[s.kind].lower()}{'' if s.kind == 'turn' else ': ' + s.title}** — "
                     f"player `{s.player}` vs advisor `{s.top.label}`, lost **{s.lost:g}**"
                     + (f" at {s.state['energy']}/{s.state['max_energy']} energy, mood {s.state['mood']}/5"
                        if s.state else ""))
            L.append(f"  - advisor: {_opt(s.top, 3)}")
            if s.player_option is not None:
                L.append(f"  - player:  {_opt(s.player_option, 3)}")
            if s.drivers:
                L.append(f"  - gap from: {_drivers(s, 5)}")
            if s.note and s.kind == "turn":
                L.append(f"  - absorb: {s.note}")
        L.append("")
    L += ["## Turn by turn", "",
          "| turn | screen | | player | advisor's pick | runner-up | lost | gap from |",
          "|---:|---|:-:|---|---|---|---:|---|"]
    for s in sc:
        title = KIND_LABEL[s.kind] if s.kind == "turn" or s.title == KIND_LABEL.get(s.kind) else \
            f"{KIND_LABEL[s.kind]}: {s.title}"
        player = s.player + (f" **{s.player_option.score:g}**" if s.player_option and s.player_option.score is not None
                             and s.kind != "final_buy" and s.status != "followed" else "")
        if s.status == "followed" and s.kind in ("turn", "event", "race"):
            player = "= advisor"
        lost = "" if s.lost is None or s.status == "followed" else f"{s.lost:g}"
        top = _opt(s.top) if s.status != "no_choice" else (s.note or "–")
        detail = _drivers(s) if s.status in ("miss", "near_tie") else ""
        if s.kind == "buy" or (s.kind in ("final_buy", "continue", "event") and s.status == "unscored"):
            detail = s.note
        L.append(f"| {s.turn} | {_cell(title)} | {MARK[s.status]} | {_cell(player)} | {_cell(top)} | "
                 f"{_cell(_opt(s.runner, 1) if s.runner else '')} | {lost} | "
                 f"{_cell(detail)} |")
    L.append("")
    return "\n".join(L)


# ---------------------------------------------------------------- cross-career rollup

def component_rollup(careers: list[Career]) -> list[tuple[str, int, int, float, float]]:
    """Per score component over every scored miss / near-tie (main turns and events):
    (component, misses it drives, near-ties it drives, points for the advisor's pick, points for the player's)."""
    drive, tie = Counter(), Counter()
    pro, con = Counter(), Counter()
    for c in careers:
        for s in c.screens:
            if s.kind not in ("turn", "event") or s.status not in ("miss", "near_tie"):
                continue
            d = s.drivers
            if not d:
                continue
            top = max(d.items(), key=lambda kv: kv[1])
            if top[1] > 0:
                (drive if s.status == "miss" else tie)[top[0]] += 1
            for k, v in d.items():
                if v > 0:
                    pro[k] += v
                else:
                    con[k] += -v
    keys = sorted(set(pro) | set(con), key=lambda k: (-drive[k], -tie[k], -pro[k]))
    return [(k, drive[k], tie[k], round(pro[k], 1), round(con[k], 1)) for k in keys]


def _pattern(s: Screen) -> str:
    if s.kind == "turn":
        return f"{s.top.label} → {s.player}"
    if s.kind == "event":
        return f"{s.title}: {s.top.label.split()[0]} → {s.player.split()[0]}"
    return f"{s.top.label} → {s.player}"


def questionable(careers: list[Career], min_careers: int = 2) -> list[dict]:
    """Disagreements the player repeated in 2+ careers (same advisor pick → same player pick):
    since the runs are played with the advice open, a repeated override is a hint that the
    advisor, not the player, is off there."""
    groups: dict[tuple[str, str], list[Screen]] = defaultdict(list)
    for c in careers:
        for s in c.screens:
            if s.kind in SCORED and s.status == "miss" and s.top is not None:
                groups[(s.kind, _pattern(s))].append(s)
    out = []
    for (kind, pat), ss in groups.items():
        runs = {s.run_id for s in ss}
        if len(runs) < min_careers:
            continue
        drv = Counter()
        for s in ss:
            for k, v in s.drivers.items():
                drv[k] += v
        known = [s.lost for s in ss if s.lost is not None]
        out.append({"kind": kind, "pattern": pat, "n": len(ss), "careers": len(runs),
                    "lost": round(sum(known), 1), "avg": round(sum(known) / len(known), 1) if known else 0.0,
                    "turns": sorted({s.turn for s in ss}),
                    "drivers": [(k, round(v / len(ss), 1)) for k, v in drv.most_common(3) if v > 0]})
    return sorted(out, key=lambda g: (-g["careers"], -g["lost"]))


def event_consistency(careers: list[Career]) -> list[dict]:
    """Events seen in 2+ careers where the player never took the advisor's pick (scored, not near-ties)."""
    by: dict[str, list[Screen]] = defaultdict(list)
    for c in careers:
        for s in c.screens:
            if s.kind == "event" and s.status in ("followed", "near_tie", "miss"):
                by[s.title].append(s)
    out = []
    for name, ss in by.items():
        runs = {s.run_id for s in ss}
        miss = [s for s in ss if s.status == "miss"]
        if len(runs) >= 2 and miss and not any(s.status == "followed" for s in ss):
            out.append({"event": name, "n": len(ss), "careers": len(runs), "misses": len(miss),
                        "player": Counter(s.player.split()[0] for s in ss).most_common(1)[0][0],
                        "advisor": Counter(s.top.label.split()[0] for s in miss).most_common(1)[0][0],
                        "lost": round(sum(s.lost or 0 for s in miss), 1)})
    return sorted(out, key=lambda g: (-g["careers"], -g["lost"]))


def render_index(b: Build, links: bool = True) -> str:
    cs = b.careers
    allsc = [s for c in cs for s in c.screens]
    L = ["# Rice Shower Advisor run reports", "",
         f"{len(cs)} careers. Agreement counts only screens with a real choice; "
         f"≤{NEAR_TIE:g} pts = followed or a near-tie. Value lost = main turns + events + races, scorer units.", "",
         "| # | trainee | final | run | turns | screens | main turns | ≤5 pts | events | races | final buy | value lost | largest | report |",
         "|---:|---|---|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---|"]
    for c in cs:
        def a(kind):
            return agreement(c.of(kind))
        t, e, r, f = a("turn"), a("event"), a("race"), c.of("final_buy")
        lost = [s.lost for s in c.screens if s.kind in SCORED and s.lost is not None and s.status != "followed"]
        link = f"[{c.slug}]({c.slug}.md)" if links and c.screens else ("–" if not c.screens else c.slug)
        L.append(f"| {c.index} | {_cell(c.chara or (c.final or {}).get('name') or '?')} | {final_label(c.final, c.estimate)} | {c.run_id} | {c.turns[0]}–{c.turns[1]} | {len(c.screens)} | "
                 f"{pct(t['followed'], t['judged'])} | {pct(t['followed'] + t['near_tie'], t['judged'])} | "
                 f"{pct(e['followed'], e['judged'])} | {pct(r['followed'], r['judged'])} | "
                 f"{f[0].note.split(';')[0] if f else '–'} | {round(sum(lost), 1):g} | {max(lost, default=0):g} | {link} |")
    L += ["", "## All careers", ""] + summary_table(allsc)
    L += ["", "Compare-tool numbers recomputed from these screens:", ""]
    for k, v in check(b).items():
        L.append(f"- {k}: {pct(*v)}")
    if b.skills_unfollowed:
        L.append(f"- final-buy screens skipped (career not captured before turn 78): {b.skills_unfollowed}")
    L += ["", "## Tuning: which score components drive the disagreements", "",
          "Over every main-turn and event miss / near-tie: the component with the largest "
          "(advisor's pick − player's pick) difference \"drives\" it. Points: summed differences in favour "
          "of the advisor's pick / of the player's.", "",
          "| component | drives misses | drives near-ties | pts for advisor's pick | pts for player's pick |",
          "|---|---:|---:|---:|---:|"]
    for k, dm, dt, pro, con in component_rollup(cs)[:20]:
        L.append(f"| {k} | {dm} | {dt} | {pro:g} | {con:g} |")
    q = questionable(cs)
    L += ["", "## Where the advisor looks questionable", "",
          "Misses the player repeated in 2+ careers (same advisor pick → same player pick). The runs are "
          "played with the advice open, so a repeated override points at the advisor.", ""]
    if q:
        L += ["| screen | advisor → player | times | careers | value lost | avg | turns | typical gap from |",
              "|---|---|---:|---:|---:|---:|---|---|"]
        for g in q[:25]:
            turns = ", ".join(map(str, g["turns"][:12])) + (" …" if len(g["turns"]) > 12 else "")
            L.append(f"| {KIND_LABEL[g['kind']]} | {_cell(g['pattern'])} | {g['n']} | {g['careers']} | {g['lost']:g} | "
                     f"{g['avg']:g} | {turns} | {_cell(', '.join(f'{k} {v:+g}' for k, v in g['drivers']))} |")
    else:
        L.append("None yet.")
    ec = event_consistency(cs)
    if ec:
        L += ["", "Events where the player never took the advisor's pick (2+ careers):", "",
              "| event | seen | careers | misses | advisor | player | value lost |", "|---|---:|---:|---:|---|---|---:|"]
        for g in ec[:20]:
            L.append(f"| {_cell(g['event'])} | {g['n']} | {g['careers']} | {g['misses']} | {g['advisor']} | "
                     f"{g['player']} | {g['lost']:g} |")
    L.append("")
    return "\n".join(L)


# ---------------------------------------------------------------- Markdown -> a plain page

CSS = """body{font:14px/1.45 system-ui,sans-serif;margin:16px;background:#fff;color:#222}
table{border-collapse:collapse;margin:8px 0}td,th{border:1px solid #ccc;padding:3px 6px;vertical-align:top}
th{background:#f3f3f3}code{background:#f3f3f3;padding:0 3px}a{color:#0b62c4}
@media (prefers-color-scheme:dark){body{background:#16181c;color:#ddd}td,th{border-color:#444}
th,code{background:#24272d}a{color:#7ab7ff}}
"""
# Narrow portrait window (Milestone 10): wide tables scroll on their own, the page does not.
# web/reports.html adds the same rule to reports written before it.
CSS += "@media (max-width:760px){body{margin:8px;font-size:13px}table{display:block;overflow-x:auto;max-width:100%}td,th{padding:2px 4px}}"


def _inline(t: str) -> str:
    t = html.escape(t, quote=False)
    t = re.sub(r"\[([^\]]+)\]\(([^)]+)\.md\)", r'<a href="\2.html">\1</a>', t)
    t = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", t)
    t = re.sub(r"`([^`]+)`", r"<code>\1</code>", t)
    return t.replace("\\|", "|")


def md_to_html(md: str, title: str = "Rice Shower Advisor report") -> str:
    """Just enough Markdown for these reports: headings, pipe tables, lists, bold, code, links."""
    out, rows, lst = [], None, 0

    def flush():
        nonlocal rows, lst
        if rows is not None:
            out.append("<table>" + "".join(rows) + "</table>")
            rows = None
        while lst:
            out.append("</ul>")
            lst -= 1
    for line in md.splitlines():
        if line.startswith("|"):
            cells = [c.strip() for c in re.split(r"(?<!\\)\|", line.strip())[1:-1]]
            if all(re.fullmatch(r":?-+:?", c) for c in cells):
                continue
            if rows is None:
                flush()
                rows = ["<tr>" + "".join(f"<th>{_inline(c)}</th>" for c in cells) + "</tr>"]
            else:
                rows.append("<tr>" + "".join(f"<td>{_inline(c)}</td>" for c in cells) + "</tr>")
            continue
        m = re.match(r"^( *)- (.*)", line)
        if m:
            if rows is not None:
                flush()
            depth = len(m.group(1)) // 2 + 1
            while lst < depth:
                out.append("<ul>")
                lst += 1
            while lst > depth:
                out.append("</ul>")
                lst -= 1
            out.append(f"<li>{_inline(m.group(2))}</li>")
            continue
        flush()
        h = re.match(r"^(#{1,4}) (.*)", line)
        if h:
            n = len(h.group(1))
            out.append(f"<h{n}>{_inline(h.group(2))}</h{n}>")
        elif line.strip():
            out.append(f"<p>{_inline(line)}</p>")
    flush()
    return (f"<!doctype html><html><head><meta charset='utf-8'><meta name='viewport' "
            f"content='width=device-width,initial-scale=1'><title>{html.escape(title)}</title>"
            f"<style>{CSS}</style></head><body>" + "\n".join(out) + "</body></html>")
