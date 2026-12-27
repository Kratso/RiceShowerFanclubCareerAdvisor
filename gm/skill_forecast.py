"""Independent training hint model shared by the live page and offline validation."""
from collections import defaultdict
from math import prod

from gm.career import affinity_tables


def tips(gain):
    return {(r["group_id"],r["rarity"]) for r in gain.get("skill_tips_array") or [] if r["level"]>0}


def outcome(run,k):
    return [k in run["inherit"], k in run["event"], any(k in ts for ts in run["training"].values())]


def union(ps):
    return 1-prod(1-p for p in ps)


class FamilyModel:
    """The same six affinity multipliers for live inspirations and independent training."""

    def __init__(self, tables):
        self.tables = tables
        self.g1 = set(tables["g1"])

    def family(self, t):
        parents = {v["position_id"]: v for v in t["succession_chara_array"]}

        def member(v, pos):
            factors = dict(divmod(f["factor_id"], 100) for f in v["factor_info_array"])
            for x in t.get("factor_extend_array") or []:
                if x["position_id"] == pos:
                    group, stars = divmod(x["factor_id"], 100)
                    factors[group] = stars
            return v["card_id"], factors, set(v.get("win_saddle_id_array") or []) & self.g1

        return member(t, 1), member(parents[10], 10), member(parents[20], 20)

    def affinity(self, *ids):
        chars = {i // 100 for i in ids}
        if len(chars) < len(ids):
            return 0
        # A cached catalog read from JSON has string keys.
        groups, points = self.tables["groups"], self.tables["points"]
        common = set.intersection(*(set(groups.get(c, groups.get(str(c), []))) for c in chars))
        return sum(points[k] if k in points else points[str(k)] for k in common)

    def sources(self, trainee, left, right):
        a, b = left[0], right[0]
        cross = self.affinity(a[0], b[0]) + 3 * len(a[2] & b[2])
        result = []
        for p, g, h in (left, right):
            gp = [self.affinity(trainee, p[0], v[0]) + 3 * len(p[2] & v[2]) for v in (g, h)]
            for v, points in zip([p, g, h], [cross + self.affinity(trainee, p[0]) + sum(gp), *gp]):
                result.append((v[0], v[1], 1 + points / 100))
        return result


class Model(FamilyModel):
    def __init__(self,db):
        super().__init__(affinity_tables(db))
        self.targets = {}
        self.names = dict(db.execute('select "index",text from text_data where category=47'))
        self.cards = dict(db.execute('select "index",text from text_data where category in (4,75)'))
        self.keys = {sid:(group,rarity) for sid,group,rarity in db.execute("select id,group_id,rarity from skill_data")}
        self.sparks = defaultdict(set)
        for group,sid in db.execute("select distinct factor_group_id,value_1 from succession_factor_effect join succession_factor using(factor_group_id) where target_type=41 and factor_type=4"):
            if sid in self.keys:
                self.sparks[self.keys[sid]].add(group)
                self.targets[group-20000] = sid
        self.hints = defaultdict(set)
        for cid,sid in db.execute("select support_card_id,hint_value_1 from single_mode_hint_gain where hint_gain_type=0"):
            if sid in self.keys:
                self.hints[cid].add(self.keys[sid])

    def predict(self,run,sid,past):
        k=self.keys[sid]
        ancestors=[]
        for i,(card,factors,mult) in enumerate(run["family"]):
            for factor in sorted(self.sparks[k]):
                if factor in factors:
                    stars=factors[factor]
                    p=union([min(1,0.03*stars*mult)]*2)
                    ancestors.append([i,self.cards.get(card,str(card)),stars,p])
        # Similar runs receive more weight. A weak, low-rate prior keeps unseen
        # event sources distinct from a definite impossibility.
        priority=sid in run["priority"]
        evidence=0
        hits=0
        card_rows=[]
        for prev in past:
            common=len(set(run["deck"]) & set(prev["deck"]))
            weight=(1+common)/7
            if prev["trainee"]!=run["trainee"]:
                weight*=.5
            if (sid in prev["priority"])!=priority:
                weight*=.5
            evidence+=weight
            hits+=weight*(k in prev["event"])
        event=(hits+.2)/(evidence+2)
        for cid in run["deck"]:
            if k not in self.hints[cid]:
                continue
            eligible=[old for old in past if cid in old["training"]]
            count=sum(k in old["training"][cid] for old in eligible)
            # Two pseudo-runs with one uniform draw per run from this card's pool.
            chance=(count+2/len(self.hints[cid]))/(len(eligible)+2)
            card_rows.append([self.cards.get(cid,str(cid)),count,len(eligible),chance])
        parts=[union(a[-1] for a in ancestors),event,union(a[-1] for a in card_rows)]
        obs=[outcome(a,k) for a in past]
        return dict(name=self.names.get(sid,str(sid)),sid=sid,gold=k[1]==2,priority=priority,
                    parts=parts,total=union(parts),carriers=ancestors,support=card_rows,
                    previous=len(past),seen=sum(map(any,obs)),events=sum(o[1] for o in obs),
                    prioritized=sum(sid in a["priority"] for a in past),
                    same=sum(a["trainee"]==run["trainee"] and a["deck"]==run["deck"] for a in past))
