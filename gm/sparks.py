"""Local skill cache, compact veteran snapshots and shared spark presets."""
from contextlib import closing
from datetime import datetime
import hashlib
import json
import logging
from pathlib import Path
import sqlite3
import threading
import time

from gm import master
from gm.spark_catalog import extract
from gm.spark_rating import rank_inputs, loopas, profiles

LOG = logging.getLogger(__name__)
# Event, display prefix, distance/surface sparks and stat sparks.
PVP_PRESETS = (
    ("cm-24", "CM24", [34, 11], [2, 3]),
    ("loh-2", "LoH2", [31, 11], [3, 4]),
    ("cm-26", "CM26", [32, 12], [3, 4]),
)
EXAMPLES = {}
EXAMPLE_COLORS = {}
DEFAULT_LINKS = {}
for event, prefix, pink, blue in PVP_PRESETS:
    for style, label in (("senko", "Pace"), ("oikomi", "End")):
        title = f"{prefix} {label}"
        EXAMPLES[title] = profiles[f"{prefix}_{label}".lower()]
        EXAMPLE_COLORS[title] = dict(pink=pink, blue=blue)
        DEFAULT_LINKS[f"{event}:{style}"] = title


def write_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    tmp.replace(path)


def read_json(path, fallback):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return fallback
    except (OSError, ValueError):
        LOG.exception("Could not read %s", path)
        return fallback


def compact(records):
    """Keep only ranking inputs. Ignore viewer IDs and older generations."""
    def sparks(t):
        result = []
        for f in t["factor_info_array"]:
            k = f["factor_id"]
            if type(k) is not int or k <= 0 or k % 100 not in (1, 2, 3):
                raise ValueError("Invalid spark")
            result.append({"factor_id": k})
        return result

    def wins(member):
        return [int(i) for i in member.get("win_saddle_id_array") or ()]

    result = []
    for t in records:
        row = {k: int(t[k]) for k in ("card_id", "rank_score", "trained_chara_id")}
        row["win_saddle_id_array"] = wins(t)
        parents = {a["position_id"]: a for a in t["succession_chara_array"]}
        row["factor_info_array"] = sparks(t)
        row["succession_chara_array"] = [
            {"position_id": i, "card_id": int(parents.get(i, {}).get("card_id") or 0),
             "win_saddle_id_array": wins(parents.get(i, {})),
             "factor_info_array": sparks(parents[i]) if i in parents else []}
            for i in (10, 20)]
        if not row["factor_info_array"]:
            raise ValueError("Missing veteran sparks")
        # Keep enhanced factors for the independent training forecast.
        row["factor_extend_array"] = [
            {"position_id": int(x["position_id"]), "factor_id": int(x["factor_id"])}
            for x in t.get("factor_extend_array") or []]
        result.append(row)
    if not result or len({r["trained_chara_id"] for r in result}) != len(result):
        raise ValueError("Empty or duplicate veterans")
    return result


def signature(path):
    stat = path.stat()
    return (str(path), stat.st_mtime_ns, stat.st_size, stat.st_ino)


def validate_preset(name, obj):
    if (not isinstance(name, str) or not name.strip() or len(name) > 80 or name in loopas
            or name in EXAMPLES or name in ("Untitled", "＋ New preset", "__proto__", "constructor")):
        raise ValueError("Choose a different preset name.")
    groups = ("pink", "blue", "gpPink", "gpBlue")
    allowed = {"must", "nice", "green", "watch", *groups}
    if not isinstance(obj, dict):
        raise ValueError("Invalid preset.")
    for key in allowed:
        ids = obj.get(key)
        if not isinstance(ids, list) or not all(type(i) is int for i in ids) or len(set(ids)) != len(ids):
            raise ValueError("Invalid target list.")
    if any(type(obj.get(c + "Min")) is not int for c in groups):
        raise ValueError("Invalid minimum.")
    if set(obj["must"]) & set(obj["nice"]):
        raise ValueError("Duplicate skill target.")
    for key in (*groups, "green"):
        weight = obj.get(key + "Weight")
        if type(weight) is not int or not 0 <= weight <= 100:
            raise ValueError("Invalid bonus.")
        allowed.add(key + "Weight")
        if key == "green":
            continue
        modes = ("Prefer", "Require one", "Require both") if key.startswith("gp") else ("Prefer", "Require")
        if obj.get(key + "Mode") not in modes or obj.get(key + "Min") not in (1, 2, 3):
            raise ValueError("Invalid spark requirement.")
        allowed.update((key + "Min", key + "Mode"))
    if set(obj) != allowed:
        raise ValueError("Unknown preset fields.")


class SparkStore:
    def __init__(self, folder, cfg):
        self.folder = Path(folder)
        self.cfg = cfg
        self.lock = threading.RLock()
        self.catalog = read_json(self.folder / "catalog.json", {})
        self.roster = read_json(self.folder / "roster.json", {})
        self.saved = read_json(self.folder / "presets.json", {})
        self.stamp = None
        self.checked = 0
        self.warning = ""
        self.rev = time.time_ns() // 1000
        self.people = []
        self._rank()

    def _rank(self):
        if self.catalog:
            cards = {int(i): s for i, s in self.catalog["cards"].items()}
            names = {int(i): s for i, s in self.catalog["names"].items()}
            self.people = rank_inputs(self.roster.get("rows", []), cards, names)

    def refresh(self, force=False):
        """Read in one SQLite snapshot, then publish only a validated replacement."""
        with self.lock:
            try:
                path = master.resolve_path(self.cfg()).resolve()
                stamp = signature(path)
                if not force and stamp == self.stamp and time.monotonic() - self.checked < 600:
                    return
                with path.open("rb") as file:
                    hasher = hashlib.sha256()
                    for block in iter(lambda: file.read(1024 * 1024), b""):
                        hasher.update(block)
                    digest = hasher.hexdigest()
                if not force and stamp == self.stamp and digest == self.catalog.get("fingerprint"):
                    self.checked = time.monotonic()
                    return
                with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=2)) as db:
                    db.execute("BEGIN")
                    skills = extract(db)
                    from gm.career import affinity_tables
                    affinity = affinity_tables(db)
                    expected = {i for i, in db.execute(
                        "select distinct factor_group_id from succession_factor where factor_type=3")}
                    if not expected or {s["green"] for s in skills if s["green"]} != expected:
                        raise ValueError("Incomplete unique skill mapping")
                    cards = dict(db.execute('select "index",text from text_data where category=4'))
                    names = {i // 100: n for i, n in db.execute(
                        'select "index",text from text_data where category=147 and "index"%100=1')}
                    if not cards or not all(20000 + s["spark"] in names for s in skills if s["spark"]):
                        raise ValueError("Incomplete game names")
                candidate = master.Master(path)
                if not candidate.available or signature(path) != stamp:
                    raise ValueError("Game database unavailable or changing")
                catalog = dict(affinity=affinity, skills=skills, cards=cards, names=names, fingerprint=digest,
                               masterDate=datetime.fromtimestamp(stamp[1]/1e9).strftime("%Y-%m-%d %H:%M"))
                if catalog != self.catalog:
                    write_json(self.folder / "catalog.json", catalog)
                    self.catalog = catalog
                    self._rank()
                    self.rev += 1
                master.publish_master(candidate)
                self.stamp, self.checked = stamp, time.monotonic()
                if self.warning:
                    self.rev += 1
                self.warning = ""
            except Exception as exc:
                warning = "Game DB unavailable. " + ("Using the last verified catalog." if self.catalog else "Waiting for a valid game database.")
                if self.warning != warning:
                    LOG.warning("%s %s", warning, exc)
                    self.rev += 1
                self.warning = warning
                self.stamp = None

    def ingest(self, records, at=None, *, additions=False):
        with self.lock:
            if at and at <= self.roster.get("at", 0):
                return
            rows = compact(records)
            if additions:
                # A training response can include only the newly finished veterans.
                merged = {row["trained_chara_id"]: row for row in self.roster.get("rows", [])}
                merged.update((row["trained_chara_id"], row) for row in rows)
                rows = list(merged.values())
            data = dict(at=at or time.time(), rows=rows)
            write_json(self.folder / "roster.json", data)
            self.roster = data
            self._rank()
            self.rev += 1

    def legacies(self, lineage, rentals=(), rental_ids=None):
        """The trainee's two parents as roster rows, None for one that can't be identified."""
        with self.lock:
            _, a, b = lineage or (0, None, None)
            roster = {v["trained_chara_id"]: v for v in self.roster.get("rows", [])}
            # A guest's game ID can collide with owned IDs. Only resolve
            # an unambiguous missing slot, never replace an owned match.
            missing = {a,b} - roster.keys() - {None}
            if len(missing)==1 and rental_ids:
                key, = missing
                matches = [r for r in rentals if rental_ids.get(r["trained_chara_id"])==key]
                if len(matches)==1:
                    roster[key] = matches[0]
            return [roster.get(a), roster.get(b)]

    def offer_data(self, lineage, offers, rentals=(), rental_ids=None, *, reroll=None):
        """Treat each roll as a future parent, using the current trainee's two legacies."""
        with self.lock:
            card, a, b = lineage or (0, None, None)
            legacies = self.legacies(lineage, rentals, rental_ids)
            parents = [{"position_id": position, "factor_info_array": (row or {}).get("factor_info_array", [])}
                       for position, row in zip((10, 20), legacies)]
            rows = [dict(trained_chara_id=o["lottery_id"], card_id=card or 0, rank_score=0,
                         factor_info_array=o["factor_info_array"], succession_chara_array=parents)
                    for o in offers if isinstance(o, dict) and o.get("lottery_id") and o.get("factor_info_array")]
            cards = {int(i): s for i, s in self.catalog.get("cards", {}).items()}
            names = {int(i): s for i, s in self.catalog.get("names", {}).items()}
            result = {"offers": rank_inputs(rows, cards, names),
                      "catalogReady": bool(names),
                      "complete": bool(names and a and b and all(legacies) and a != b)}
            if reroll and reroll["remaining"] is not None:
                result["remaining"] = reroll["remaining"]
                if result["remaining"] and result["complete"]:
                    from gm.reroll import forecast
                    result["reroll"] = forecast(reroll["state"], reroll["score"], lineage, legacies,
                                                result["offers"])
            return result

    def import_presets(self, entries):
        """Validate the entire batch before writing. Imports never replace an existing preset."""
        if not entries or len(entries) > 100:
            raise ValueError("Import between 1 and 100 presets.")
        with self.lock:
            for name, obj in entries.items():
                validate_preset(name, obj)
                if name in self.saved:
                    raise ValueError("Preset already exists. Choose a new name.")
            updated = {**self.saved, **entries}
            write_json(self.folder / "presets.json", updated)
            self.saved = updated
            self.rev += 1

    def save(self, body):
        name, preset = body.get("name"), body.get("preset")
        validate_preset(name, preset)
        with self.lock:
            if self.saved.get(name) != body.get("previous"):
                raise ValueError("This preset changed elsewhere. Reload before saving.")
            updated = {**self.saved, name: preset}
            write_json(self.folder / "presets.json", updated)
            self.saved = updated
            self.rev += 1

    def snapshot(self, revision=-1):
        with self.lock:
            if self.rev == revision:
                return None
            return dict(revision=self.rev, warning=self.warning, people=self.people, saved=self.saved,
                        loopas=loopas, examples=EXAMPLES, exampleColors=EXAMPLE_COLORS,
                        skills=self.catalog.get("skills", []),
                        names=self.catalog.get("names", {}), masterDate=self.catalog.get("masterDate", "pending"))
