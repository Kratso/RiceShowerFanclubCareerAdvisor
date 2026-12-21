"""Extract all skills and inheritance targets from the local English game master."""
import re
import sqlite3

STYLES = ("", "Front Runner", "Pace Chaser", "Late Surger", "End Closer")
DISTANCES = ("", "Sprint", "Mile", "Medium", "Long")


def requirement(conditions, key, labels):
    values = set(re.findall(rf"\b{key}==([1-4])\b", conditions))
    return labels[int(values.pop())] if len(values) == 1 else ""


def extract(db):
    """Use actual hint effects to avoid assuming skill IDs equal spark IDs."""
    names = {(cat, key): " ".join(text.replace("\\n", " ").split())
             for cat, key, text in db.execute(
                 'SELECT category, "index", text FROM text_data WHERE category IN (47,48,147,172)')}
    skills = {sid: (rarity, group, rate, " ".join(c or "" for c in conditions))
              for sid, rarity, group, rate, *conditions in db.execute(
                  "SELECT id, rarity, group_id, group_rate, precondition_1, condition_1, "
                  "precondition_2, condition_2 FROM skill_data ORDER BY id")}
    # Evolution unlocks at the card rank of the underlying rare skill.
    original = dict(db.execute("""
        SELECT u.skill_id, a.skill_id FROM skill_upgrade_description u
        JOIN available_skill_set a ON u.card_id=a.available_skill_set_id AND u.rank=a.need_rank
    """))
    green, white, by_group, extras = {}, {}, {}, {}
    for kind, group, hint in db.execute("""
        SELECT DISTINCT f.factor_type, f.factor_group_id, e.value_1
        FROM succession_factor f JOIN succession_factor_effect e USING(factor_group_id)
        WHERE f.factor_type IN (3,4) AND e.target_type=41 ORDER BY f.factor_group_id
    """):
        if kind == 3:
            # Inherited skill IDs are 800000 above the corresponding unique.
            green[hint] = green[hint - 800000] = group
            continue
        key = group - 20000
        if hint in white:
            # Enhanced scenario sparks grant the same hint as the plain version.
            extras[key] = hint
        else:
            white[hint] = key
            by_group[skills[hint][1]] = key

    rows = []
    for sid, (rarity, group, rate, conditions) in skills.items():
        kind = {1: "Normal", 2: "Rare", 3: "Unique", 4: "Unique", 5: "Unique", 6: "Evolved"}[rarity]
        if rate < 0:
            kind = "Negative"
        elif sid in green and rarity == 1:
            kind = "Inherited"
        # Gold, evolved and double circle skills alias the group's basic spark.
        base_group = skills[original.get(sid, sid)][1]
        key = by_group.get(base_group) if rate > 0 else None
        unique = green.get(sid + 90000 if rarity == 3 else sid)
        rows.append(dict(id=sid, name=names[47, sid], description=names.get((48, sid), ""),
                         kind=kind, style=requirement(conditions, "running_style", STYLES),
                         distance=requirement(conditions, "distance_type", DISTANCES),
                         spark=key, sparkName=names[147, (20000 + key) * 100 + 1] if key else "",
                         direct=sid in white or kind == "Inherited", green=unique))
    for key, hint in extras.items():
        fid = (20000 + key) * 100 + 1
        rows.append(dict(id=-key, name=names[147, fid], description=names.get((172, fid), names[48, hint]),
                         kind="Spark", style="", distance="", spark=key,
                         sparkName=names[147, fid], direct=True, green=None))
    expected = {group - 20000 for group, in db.execute(
        "SELECT DISTINCT factor_group_id FROM succession_factor WHERE factor_type=4")}
    direct = [row["spark"] for row in rows if row["direct"] and row["spark"] is not None]
    if set(direct) != expected or len(direct) != len(expected):
        raise ValueError("Check skill-to-spark mappings for this game version")
    return rows
