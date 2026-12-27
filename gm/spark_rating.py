"""Parent scoring inputs and shipped preset targets."""

APTITUDE_GROUPS = {"short": 31, "mile": 32, "middle": 33, "long": 34,
                   "nige": 21, "senko": 22, "sashi": 23, "oikomi": 24, "turf": 11, "dirt": 12}

# Target keys are factor_id // 100 - 20000. The last two digits are stars.
# Profiles and visible (rank score, rating in hundredths) in screenshot order.
profiles = {
    "loh2_pace": ([190, 160, 159, 43, 255, 1009, 65, 99, 217, 204, 58, 97, 132],
                  [1, 4, 13, 18, 15, 21, 33, 36, 51, 203, 247, 134, 96, 131, 161, 165, 166]),
    "loh2_end": ([202, 159, 43, 255, 1009, 65, 240, 217, 97, 146],
                 [1, 4, 13, 18, 15, 21, 27, 33, 36, 51, 203, 96, 145, 161, 165, 166, 49]),
    "cm26_pace": ([267, 190, 231, 160, 159, 108, 226, 233, 230, 167, 104, 132],
                  [2, 221, 13, 18, 15, 21, 224, 225, 216, 153, 168, 51, 49, 103, 131, 1013, 161, 165, 166]),
    "cm26_end": ([240, 202, 159, 211, 227, 232, 70, 233, 230, 167, 104, 146],
                 [2, 221, 13, 18, 15, 21, 224, 225, 216, 168, 51, 49, 103, 145, 1009, 203, 161, 165, 166]),
    "pace": ([132, 159, 161, 190, 1003, 1009, 1010], [33, 36, 46, 49, 51, 58, 131, 134, 160, 165, 166, 203, 237, 241, 243, 247, 248, 255, 1001, 1013, 1026, 1028]),
    "end": ([46, 49, 146, 159, 161, 1003, 1009, 1010], [33, 36, 51, 63, 64, 145, 148, 165, 166, 202, 203, 240, 249, 255, 1001, 1008, 1013, 1026, 1028]),
    "cm24_pace": ([46, 49, 58, 118, 132, 159, 161, 165, 166, 241, 248], [1, 6, 13, 15, 17, 21, 56, 57, 74, 75, 117, 120, 121, 131, 135, 190, 219, 237, 247]),
    "cm24_end": ([46, 49, 63, 118, 146, 159, 161, 165, 166, 238], [1, 6, 13, 15, 17, 21, 62, 64, 74, 75, 117, 120, 121, 145, 149, 158, 201, 202, 249]),
}
# Solid and dotted targets from the four Loopa screenshots, in display order.
common = [1009, 1010, 159, 49]
loopas = {
    "Front": ([1009, 126, 45, 1005, 160], [161, 246, 239, 203, 124, 125]),
    "Pace": (common, [161, 203, 165, 166, 132, 131, 190]),
    "Late": (common + [245], [161, 203, 215, 165, 166, 60, 139, 138, 141]),
    "End": (common, [161, 203, 64, 165, 166, 146, 145]),
}


def factors(record):
    return {f["factor_id"] // 100 - 20000: f["factor_id"] % 100 for f in record["factor_info_array"]}


def family(record):
    parents = {p["position_id"]: p for p in record["succession_chara_array"]}
    return [factors(record), factors(parents[10]), factors(parents[20])]



# The public https://training.umaladder.moe/borrows model gives + sparks
# hint rolls but counts only ordinary copies for the creation multiplier.
PLUS = {**{k: k + 20 for k in range(1001, 1006)}, **{k: k + 6 for k in range(1008, 1014)}}


def chance(trio, key):
    miss = 1.0
    carriers = 0
    for member, affinity in zip(trio, (220, 63, 63), strict=True):
        carriers += key in member
        for spark in (key, PLUS.get(key)):
            stars = member.get(spark, 0)
            miss *= (1 - 0.03 * stars * (1 + affinity / 100)) ** 2
    return (1 - miss) * 0.2 * 1.1 ** carriers


# Chance that a learned skill becomes a white spark, by its tier, x1.1 per ancestor (both parents
# and all four grandparents) with that spark. Recorded spark rolls: 173 sparks, 171 predicted.
SPARK_CHANCE = {"white": 0.20, "double": 0.25, "gold": 0.40}
STAR_ODDS = {1: 0.40, 2: 0.52, 3: 0.08}          # stars of a spark that hits, on the same rolls


def spark_chance(tier, key, ancestors):
    return min(1.0, SPARK_CHANCE[tier] * 1.1 ** sum(key in a for a in ancestors))


def spark_gain(key, parents):
    """What spark `key` on a new veteran adds to her preset rating, before the must / nice weight,
    averaged over its stars. `parents`: the factors of her two parents."""
    trio = [{}, *parents]
    return sum(p * chance([{key: n}, *parents], key) for n, p in STAR_ODDS.items()) - chance(trio, key)


def rank_inputs(records, cards, names):
    keys = [k - 20000 for k in names if 20000 < k < 30000]
    people = []
    for t in records:
        trio = family(t)
        own = {k + 20000: stars for k, stars in trio[0].items()}
        grandparents = [{k + 20000: stars for k, stars in member.items()
                         if 0 < k + 20000 <= 34} for member in trio[1:]]
        points = {k: chance(trio, k) for k in keys
                  if any(k in p or PLUS.get(k) in p for p in trio)}
        people.append(dict(name=cards.get(t["card_id"], f"Card {t['card_id']}"), rank=t["rank_score"],
                           id=t["trained_chara_id"], own=own, grandparents=grandparents, points=points))
    return people
