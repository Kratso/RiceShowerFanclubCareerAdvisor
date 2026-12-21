"""Join scheduled programs to distinct G1 trophies won by the selected parents."""
import os
from pathlib import Path
import sqlite3

import msgpack


def schedule(master):
    db = sqlite3.connect(master.as_uri()+"?mode=ro", uri=True)
    try:
        # Match the advisor's G1 saddle filter. Calendar programs for the same
        # race in different years count once per parent.
        return {program:(saddle, title or f"Program {program}",grade)
                for program,saddle,title,grade in db.execute("""
            SELECT p.id,s.id,t.text,r.grade
            FROM single_mode_program p
            JOIN race_instance i ON i.id=p.race_instance_id
            JOIN race r ON r.id=i.race_id
            LEFT JOIN single_mode_wins_saddle s ON s.race_instance_id_1=i.id
                AND s.win_saddle_type=3 AND r.grade=100
            LEFT JOIN text_data t ON t.category=28 AND t."index"=i.id
        """)}
    finally:
        db.close()


def win_index(rows):
    out = {}
    for row in rows:
        key = row["trained_chara_id"],row["card_id"],row["rank_score"]
        wins = row.get("win_saddle_id_array")
        value = set(wins) if wins is not None else None
        if key in out and out[key] != value:
            value = None
        out[key] = value
    return out


def roster():
    folder = Path(os.environ["LOCALAPPDATA"])/"GM Advisor/captures"
    owned = guests = None
    for f in sorted(folder.glob("*R.msgpack"), reverse=True)[:500]:
        try:
            if f.stat().st_size < 50000:
                continue
            b = msgpack.unpackb(f.read_bytes(),raw=False,strict_map_key=False)["data"]
            if guests is None and "succession_trained_chara_data" in b:
                guests = win_index(b["succession_trained_chara_data"]["succession_trained_chara_array"])
            if owned is None:
                rows = (b.get("single_mode_finish_common") or b).get("trained_chara")
                if isinstance(rows,list) and rows:
                    owned = win_index(rows)
            if owned is not None and guests is not None:
                break
        except (ValueError,TypeError,AttributeError,KeyError,OSError):
            continue
    return owned or {}, guests or {}


def overlap(data, programs, pools):
    agenda = data.get("agenda")
    if not agenda:
        return None
    planned = agenda["races"]
    scheduled = set()
    titles = {s:name for s,name,_ in programs.values() if s is not None}
    unknown = 0
    for year,program in planned:
        race = programs.get(program)
        if race is None or (race[2]==100 and not race[0]):
            unknown += 1
        elif race[0]:
            scheduled.add(race[0])
    parents = []
    for key in ("first","second"):
        p = data.get(key)
        parents.append(pools[int(bool(p["rental"]))].get((p["id"],p["card"],p["rank"])) if p else None)
    if None in parents:
        return "Parent win data unavailable", []
    left,right = [wins & titles.keys() for wins in parents]
    both = left & right
    def score(wins):
        return f"{len(wins & scheduled)}/{len(wins)}"
    title = f"{len(planned)} races  ·  {len(scheduled)} distinct G1s  ·  P1 {score(left)}  ·  P2 {score(right)}  ·  Both {score(both)}"
    if unknown:
        title += f"  ·  {unknown} unmapped"
    if agenda.get("count",len(planned))!=len(planned):
        title += "  ·  updating"
    rows = []
    for k in sorted(left|right|scheduled, key=lambda x:(x in scheduled,x not in both,titles[x])):
        rows.append((titles[k],k in left,k in right,k in scheduled))
    return title,rows
