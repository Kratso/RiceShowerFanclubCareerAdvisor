# Rank icons

The panel (`web/index.html`, `rankBadge`) shows `<grade>.png` from this folder when it is here,
and a coloured badge otherwise. Name each file after the grade label `gm.finish.grade` gives,
with `+` written `p`:

    G.png Gp.png F.png Fp.png ... S.png Sp.png SS.png SSp.png
    UG.png UG1.png ... UG9.png UF.png UF1.png ... UE.png ...

Square or wide PNGs both work: the height follows the badge size. `GET /api/rank-icons` lists
what is here; `packaging/gm_advisor.spec` bundles every PNG.
