# Plan: live rating and rank, and the final-turn screen

Status: **main addition built** (2026-12-12): blocks 1, 3 and 4, the panel, and
`tools/compare_rating.py`. Added since: the rank icons for every grade from G to UA9 (source in
[web/img/rank](../web/img/rank/README.md); there is no `tools/fetch_rank_icons.py`), and the SP
optimizer for rating and TT score ([notes](sp_optimizer_exploration.md)). Not built: the T78
prediction against the real rating in each career report (step 7). The sections below are the
original plan.

Accuracy on 19 captured careers (`py tools\compare_rating.py captures`): the final screen after
the shop's confirms, with the evolution pick, is off by 18 points on average (worst +181), with
the grade right on 17/19 (the misses are within a few points of a band edge, plus one career
where an evolution was likely not picked). At the race result, before anything is bought, the
activity list's prediction is off by 161 points on average, mostly because the player's buys
differ from the list.

## What already exists

- `gm/rating.py`: `estimate(chara, master)` gives the rating from stats (50-point block slopes),
  skills (`skill_data.grade_value` × aptitude multiplier) and the unique skill (170 per level).
  It was fitted on 192 end screens: held-out error about 10 points, worst about 55.
  `rank_of(score)` reads the bands from `single_mode_rank`.
- `gm/finish.py`: `grade(rank)` gives labels from G to UA9. `parse_finish` reads the real
  `rank_score` from the end screen.
- `gm/report.py`: already uses the estimate for careers that have no captured end screen.
- `gm/skills.py`: the end-of-run list is a group knapsack over activity value, with goal kinds
  `cm` / `loh` / `tt` from `gm/targets.py`. On T78 it switches to "last chance: spend it all".
- Panel: the `#finish` end screen exists, and the Skills card opens automatically on T78.

The new work is mostly plumbing and presentation. The math is already there.

## 1. Rating module: from estimate to a live model (`gm/rating.py`)

Add, with tests in `tests/test_rating.py`:

- `breakdown(chara, master) -> Rating`: total, stats part (per stat), skills part (per skill,
  with the multiplier used), unique part, `rank`, `grade`, band `lo/hi`, `next_grade`,
  `to_next` (points to the next band), `prev_grade`.
- `from_state(state, master)`: builds the `chara` dict from `RunState` (stats, aptitudes,
  `learned_skills` with levels, unique level). This avoids keeping the raw `chara_info` around.
- `skill_gain(sid, state, master)`: the rating a purchase adds. **Tier upgrades replace:**
  buying ◎ over ○, or a gold over its white, replaces the lower skill in `skill_array`. The
  captures agree: one career bought 18 skills and its skill count went from 5 to 16. So gain =
  grade(new) − grade(the lower tier it replaces, if owned). When the lower tier is bought in
  the same order, only the top tier counts, even though both are paid for.
- `projected(state, stat_model, skill_plan)`: the end-of-run rating from the targets
  projection (`StatModel.lines[s].projected`, capped) plus the current end-of-run skill list.
  The live view shows it as "≈UG3 now → ≈UG5 at T78".
- Stat-point marginal value `stat_slope(value)`, so the scorer and the panel can say "+10 Speed ≈
  +X rating". It is display only, with no change to the scorer in this milestone.

Validation: a `tools/compare_rating.py` that runs `estimate` on the last pre-finish turn of every
captured career and compares it with the end screen's `rank_score`. It reports the mean and worst
error, and the share of careers where the predicted grade is right. Gate: grade right on ≥ 90% of
careers. Refit `SLOPES` when the data grows.

## 2. Rank images

- Assets in `web/img/rank/<label>.png` (G … SS+, UG … UA9 and above). Source: extract from the
  game's asset bundle (the rank badge atlas, `utx_ico_rank_*` style names), or take GameTora's
  rank icons as the fallback. `tools/fetch_rank_icons.py` records where each icon came from.
- Fallback when an image is missing: the current gold text badge. The panel must never break
  without the icons.
- `packaging/gm_advisor.spec`: add `web/img` to the bundled data.
- The icons are committed to git (decided).

## 3. Live rating during the run

- `gm/serialize.py`: add a `"rating"` block to `advice_to_dict`: `{score, grade, icon, to_next,
  next_grade, band:[lo,hi], projected:{score, grade}, parts:{stats, skills, unique}}`.
  It is `None` without master.mdb.
- Panel, top strip (`renderTop`): a small rank badge with the rating and a thin progress bar to
  the next grade. Hovering shows the breakdown and the projection.
- Skills card rows: add a `+rating` column next to the activity value, so each buy shows what
  it does to the rating.
- Cost: `estimate` is cheap (sums over about 40 skills), so it can run every turn.

## 4. T78 final screen: rating centre stage

**Trigger:** the turn 78 race-result response, the one carrying `race_reward_info` /
`race_history` with `chara_info.turn == 78`. Until `single_mode_finish_common` arrives, this view
replaces the normal live layout, just as `#finish` does after it.

**The turn-78 packet sequence**, from 3 captured careers (`captures/`, 41 finished careers in all):

1. Race result (`race_reward_info`, `race_history`): **the trigger**.
2. The ending events, one event request and response each: 205025 (+130-135 SP), 205026
   (+60 SP), then 2-3 small ones (event 10 / 2 / 24 / 6, +10-20 SP each). **SP rises by about
   230-240 after the race result**: 2278 → 2519, 2240 → 2471 and 2304 → 2540. The screen
   must update on each of these packets, and show the SP still to come while events remain
   ("2278 SP + ~240 from the ending events"). The buy lists should use that total, not the SP
   at the race result. **The events also raise every stat**, by 69 in all (36 from 10 / 205026,
   16 from 24, 5 from 6; half past 1200, capped). That's worth about 1,200 rating, so the lists
   include it (`gm.races.ENDING_STATS_LEFT`, `gm.rating.ending_stats`).
3. One `gain_skill_info_array` request per **confirm** in the shop, with a response holding the
   updated `chara_info` (`skill_array`, `skill_point`). One career confirmed twice (10 skills,
   then 7). Each confirm re-runs the screen: actual rating now, the rest of the list for the SP
   left.
4. **No packets while selecting skills** before confirming: no request appears between the
   last ending event and the first confirm. So the screen can't follow selections, only
   confirmed purchases.
5. `skill_id_array` (the evolution pick) → `single_mode_factor_select_common`, then the
   factor-lottery request → `single_mode_finish_common` (the `#finish` screen).

`gm/parse.py` / `web/app.py` need a "final phase" flag set by step 1 and cleared by step 5.
The ending-event and confirm responses are parsed as normal turn-78 states, which they already
are.

Layout (new `#final` block, sharing styles with `#finish`):

1. **Head:** large rank icon, rating, "N to <next grade>" and band progress. After the planned
   buys it shows "→ <grade> <rating> if you buy the list".
2. **Two buy lists side by side** (one column on the narrow overlay):
   - **For <activity>**: the existing `skills.plan` for the run's goal (CM / LoH / TT event and
     style), with each skill's `+rating`.
   - **For rating**: a knapsack over `skill_gain` for the same SP. Its total gives the best
     rating reachable with the SP left.
   - A line comparing them: "Activity list: UG4 21,880 · Rating list: UG5 22,310 (−0.9 activity
     value)", so the trade-off is visible.
3. **Remaining SP** and the cheapest skill that would cross the next grade boundary, if any
   ("buy X (120 SP) to reach UG5").
4. Then the career finish packet arrives, and the `#finish` screen shows the real rating next to
   the T78 prediction (a live check of the estimator).

Selected activity = the run goal already picked in run setup (`targets.Goal`: kind, event,
variant, style, distance). No new picker.

## 5. Steps and order

1. ~~Check tier replacement and the post-race packets~~: done, see blocks 1 and 4.
2. `rating.py` additions + tests + `tools/compare_rating.py`.
3. `skills.py`: `plan_for(state, cfg, sp, value_fn)`, so the same knapsack runs on activity value
   or on rating gain (refactor `plan`, don't fork it).
4. Serialize the `rating` block and the T78 `final` block.
5. Panel: top badge, Skills `+rating` column, `#final` view, narrow-layout check in the overlay.
6. Rank icons + packaging.
7. Report: show the T78 prediction against the real rating in each career report.

## Live SP optimizer for rating and TT score (built after this milestone)

What shipped is in [sp_optimizer_exploration.md](sp_optimizer_exploration.md#status-2026-12-12).
The original outline:

Reference: daftuyda.moe/optimizer. Its page doesn't expose its formulas. It has modes
"Optimize For Rating" and "Team Trials (Consistent)", scored by consistency (60%) and cost
efficiency (40%), with outputs such as expected / total SV, SV per SP and an activation score.

- **Rating maxxing, live:** each turn, the knapsack from step 3 on `skill_gain` with the
  *projected* T78 SP, plus how many hints are still likely. It answers "what to plan for" and
  feeds buy-now ("this skill is hint 4 and in the rating list"). An optional run goal
  `rating` makes this the default value function.
- **TT score maxxing:** needs a Team Trials score model: points per skill activation, how often
  each skill fires (condition, phase, style, distance), and the race-placement points. Research
  first. The `tt` goal kind exists already, but its skill values are only the generic effect
  values. Possible sources: the optimizer's script bundle, and community TT score tables.
- **Mixed objective:** a slider between activity value and rating, with the knapsack on
  `w·activity + (1−w)·rating_gain`.

## Decided

- A ◎ / gold purchase replaces its lower tier (confirmed by the player and by the captures).
- The turn-78 race-result packet triggers the final screen. It updates on every ending event and
  every shop confirm. Selections before a confirm send no packet.
- The rank icons are committed to git.

## Open

- The SP from the ending events: a fixed estimate (~235), or per event from master.mdb /
  `data/events.sqlite`? Per event is better, because the small events differ by career.
