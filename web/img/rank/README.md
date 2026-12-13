# Rank icons

The 88 transparent PNGs cover the grades returned by `gm.finish.grade` from G through UA9.
Artwork © Cygames, Inc., Umamusume: Pretty Derby. Extracted from the
[rank atlas](https://beta.daftuyda.moe/assets/Rank_tex.png) used by
[UmaTools](https://beta.daftuyda.moe/rank-breakdown) using its
[grade mapping](https://beta.daftuyda.moe/js/rating-shared.js).
The tiles are 154 × 154 pixels on a 158-pixel grid starting at (4, 152).

Use the grade as the filename with `+` written as `p` (e.g. `SSp.png`).
The panel loads the PNGs locally and falls back to plain text if an image is unavailable.
`GET /api/rank-icons` lists the files and `packaging/gm_advisor.spec` bundles them.
