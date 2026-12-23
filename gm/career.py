"""Career planner data and one-use handoff to the run target store."""
from collections import defaultdict
import hashlib
import json
import time

from gm.spark_rating import PLUS, family, loopas, rank_inputs
from gm.sparks import DEFAULT_LINKS, EXAMPLES, EXAMPLE_COLORS, compact, read_json, write_json
from gm.state import DISTANCES, STYLES
from gm.targets import GOAL_KINDS, event_variants, pvp_events


def affinity_tables(db):
    points = dict(db.execute("select * from succession_relation"))
    groups = defaultdict(list)
    for group, char in db.execute("select relation_type,chara_id from succession_relation_member"):
        groups[char].append(group)
    g1 = [r[0] for r in db.execute("""select s.id from single_mode_wins_saddle s
        join race_instance i on i.id=s.race_instance_id_1 join race r on r.id=i.race_id
        where r.grade=100 and s.win_saddle_type=3""")]
    apt = {card: dict(zip([31,32,33,34,21,22,23,24,11,12], grades))
           for card, *grades in db.execute("""select distinct card_id,proper_distance_short,
           proper_distance_mile,proper_distance_middle,proper_distance_long,
           proper_running_style_nige,proper_running_style_senko,proper_running_style_sashi,
           proper_running_style_oikomi,proper_ground_turf,proper_ground_dirt from card_rarity_data""")}
    return dict(points=points, groups=dict(groups), apt=apt, g1=g1)


def preset(pair, name=None):
    colors = EXAMPLE_COLORS.get(name, {})
    pink, blue = colors.get("pink", []), colors.get("blue", [])
    mode = "Require" if colors else "Prefer"
    return dict(green=[], must=pair[0], nice=pair[1], pink=pink, blue=blue,
                pinkMode=mode, blueMode=mode, gpPink=pink, gpBlue=blue, gpPinkMin=2, gpBlueMin=2,
                pinkWeight=30, blueWeight=20, gpPinkWeight=15, gpBlueWeight=10, greenWeight=5 if colors else 0)


def planner_data(sparks, rentals):
    with sparks.lock:
        catalog = sparks.catalog
        owned = sparks.roster.get("rows", [])
        saved = sparks.saved
    tables = catalog.get("affinity", {})
    cards = {int(i): s for i, s in catalog.get("cards", {}).items()}
    names = {int(i): s for i, s in catalog.get("names", {}).items()}
    g1 = set(tables.get("g1", []))
    people = rank_inputs(owned + rentals, cards, names)
    for row, t in zip(people, owned + rentals):
        row["card"] = t["card_id"]
        row["wins"] = sorted(g1.intersection(t.get("win_saddle_id_array", [])))
        row["tree"] = []
        parents = {p["position_id"]: p for p in t["succession_chara_array"]}
        for member, factors in zip([t, parents[10], parents[20]], family(t)):
            shared = len(set(row["wins"]).intersection(member.get("win_saddle_id_array", [])))
            row["tree"].append(dict(card=member.get("card_id"), shared=shared,
                                    sparks={k+20000:s for k,s in factors.items()}))
        row["complete"] = bool(g1 and all(g["card"] for g in row["tree"]))
        del row["grandparents"]
    presets = {k: preset(v) for k,v in loopas.items()}
    presets.update({k: preset(v, k) for k,v in EXAMPLES.items()})
    return dict(cards=cards, names=names, people=people, plus=PLUS, presets={**presets, **saved},
                groups=tables.get("groups", {}), points=tables.get("points", {}), apt=tables.get("apt", {}))


class CareerSetup:
    def __init__(self, sparks):
        self.sparks = sparks
        self.path = sparks.folder / "career.json"
        self.data = read_json(self.path, {"links": dict(DEFAULT_LINKS)})
        # Older plans already offered CM24. Preserve their unlinks and custom choices.
        if not self.data.get("pvpLinksV2"):
            for key, name in DEFAULT_LINKS.items():
                if not key.startswith("cm-24:"):
                    self.data["links"].setdefault(key, name)
            self.data["pvpLinksV2"] = True
        self.rental_ids = {}
        self.rentals = []
        self.run = None
        self.seq = 0
        self.agendas = []
        self.agenda_revision = 0

    def update(self, **changes):
        data = {**self.data, **changes}
        write_json(self.path, data)
        self.data = data

    def preset_names(self):
        return [*loopas, *EXAMPLES, *self.sparks.saved]

    def stage(self, body, cfg):
        events = pvp_events(cfg)
        event_id = body.get("event") or None
        if not isinstance(event_id, (str, type(None))) or event_id and event_id not in events:
            raise ValueError("Unknown event.")
        event = events.get(event_id)
        style, variant = body.get("style"), body.get("variant") or ""
        name = body.get("preset")
        if not isinstance(name, str) or name not in self.preset_names():
            raise ValueError("Choose an existing preset.")
        kind = event_id.split("-")[0] if event else body.get("type")
        distance = event["distance"] if event else body.get("distance")
        if style not in STYLES or kind not in GOAL_KINDS or distance not in DISTANCES:
            raise ValueError("Invalid run settings.")
        if variant and (not event or variant not in event_variants(event)):
            raise ValueError("Unknown variant.")
        goal = dict(event=event_id, style=style, variant=variant, type=kind, distance=distance)
        links = dict(self.data["links"])
        if event and "link" in body:
            key = f"{event_id}:{style}"
            if body["link"]:
                links[key] = name
            else:
                links.pop(key, None)
        parents = body.get("parents", [])
        trainee = body.get("trainee")
        if (not isinstance(parents, list) or len(parents) > 2
                or any(i is not None and type(i) is not int for i in [*parents, trainee])):
            raise ValueError("Invalid planned family.")
        selection = dict(goal=goal, preset=name, trainee=trainee, parents=parents)
        self.update(links=links, pending=selection, staged_at=time.time())
        return {"links": links, "pending": selection}

    def observe(self, ev, store):
        # Saved decks are optional comparisons. Only the probe identifies live edits.
        if ev.phase == "setup" or ev.agendas is not None:
            self.agendas = []
            for item in ev.agendas or []:
                try:
                    number = int(item["deck_num"])
                    races = [[int(r["year"]), int(r["program_id"])] for r in item["race_array"]]
                    if 0 < number and len(races) <= 128:
                        self.agendas.append(dict(number=number, name=str(item.get("deck_name") or ""),
                                                 races=races))
                except (KeyError, TypeError, ValueError, OverflowError):
                    continue
            self.agenda_revision += 1
        if ev.phase == "setup":
            self.run = None
            self.rentals = []
            self.rental_ids = {}
            used = set()
            for t in ev.rentals or []:
                try:
                    # Keep a rental selected across reordered lists without storing account IDs.
                    row, = compact([{**t, "trained_chara_id": 0}])
                    key = hashlib.blake2b(json.dumps(row, sort_keys=True).encode(), digest_size=6)
                    local_id = -1 - int.from_bytes(key.digest(), "big")
                    while local_id in used:
                        local_id -= 1
                    used.add(local_id)
                    row["trained_chara_id"] = local_id
                    self.rentals.append(row)
                    self.rental_ids[local_id] = t.get("trained_chara_id")
                except (KeyError, ValueError, TypeError):
                    continue
            self.seq += 1
            return
        if ev.phase == "idle" or ev.kind == "finish":
            self.run = None
            self.rentals = []
            if self.data.get("pending") and ev.at >= self.data["staged_at"]:
                self.update(pending=None)
            return
        run = ev.career_id or (ev.state.run_id or "manual" if ev.state else None)
        if not run or run == self.run:
            return
        pending = self.data.get("pending")
        if pending and ev.at >= self.data["staged_at"]:
            # Preserve any stat edits. The picker is resolved before the first advise().
            entry = store.run(run) or {}
            store.set_run(run, {**entry, "goal": pending["goal"], "spark_preset": pending["preset"]})
            self.update(pending=None)
        self.run = run

    def preset(self, name):
        """A preset's full settings by name, None when unknown."""
        if name in loopas or name in EXAMPLES:
            return preset(loopas.get(name) or EXAMPLES[name], name)
        return self.sparks.saved.get(name)

    def context(self, store, cfg):
        entry = store.run(self.run) if self.run else None
        if not entry:
            return {}
        goal = entry.get("goal") or {}
        event = pvp_events(cfg).get(goal.get("event"))
        name = entry.get("spark_preset")
        targets = self.preset(name)
        return dict(goal=goal, eventName=event["name"] if event else "", preset=name,
                    must=(targets or {}).get("must", []), nice=(targets or {}).get("nice", []))
