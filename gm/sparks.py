"""Local veteran snapshots for inspiration tracking."""
import json
import logging
from pathlib import Path
import threading
import time

LOG = logging.getLogger(__name__)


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

    result = []
    for t in records:
        row = {k: int(t[k]) for k in ("card_id", "rank_score", "trained_chara_id")}
        def wins(member):
            return [int(i) for i in member.get("win_saddle_id_array") or ()]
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
        result.append(row)
    if not result or len({r["trained_chara_id"] for r in result}) != len(result):
        raise ValueError("Empty or duplicate veterans")
    return result


class SparkStore:
    def __init__(self, folder, cfg):
        self.folder = Path(folder)
        self.cfg = cfg
        self.lock = threading.RLock()
        self.roster = read_json(self.folder / "roster.json", {})

    def ingest(self, records, at=None):
        with self.lock:
            if at and at <= self.roster.get("at", 0):
                return
            data = dict(at=at or time.time(), rows=compact(records))
            write_json(self.folder / "roster.json", data)
            self.roster = data
