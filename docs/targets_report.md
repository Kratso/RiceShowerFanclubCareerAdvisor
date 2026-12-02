# Target stats (Milestone 4) and burst / race-window fixes

Per-run target stats that drive the scorer and appear in the panel, plus three fixes found
while playing (a crash on a stale config, a missed Late-Dec burst, races assumed on turns
that have none). Code: `gm/targets.py`, `gm/evaluate.py`, `gm/pacing.py`, `gm/calendar.py`,
`tools/build_pace_curve.py`, `web/app.py`, `web/index.html`. Tests: `tests/test_targets.py`.

## Summary

| | before | after |
|---|---|---|
| Two-career snapshot (`--until 1796229421481059100`, 128 choices): top-1 | 79 (62%) | **79 (62%)** |
| … top-3 | 112 (88%) | 111 (87%) |
| … absorb-or-hold on Wisdom-ready turns | 23/30 (77%) | 23/30 (77%) |
| Full capture (`--until 1796235688845744200`, 4 careers, 201 choices): top-1 | 121 (60%) | 119 (59%) |
| … top-3 | 176 (88%) | 175 (87%) |
| … absorb-or-hold | 36/45 (80%) | 35/45 (78%) |
| Milestone 3 snapshot (`--until 1796227521611554100`, 68 choices): top-1 | 42 (62%) | 42 (62%) |

"Before" is the committed code (HEAD `6f5074b`) replayed by the same harness from a
`git archive` copy. One of the two lost picks on the full capture is intended: run 3 t68,
where the player absorbed Red and missed the turn-72 burst (fix 2 below).

Tests: 126 (98 existing + 28 in `tests/test_targets.py`), all passing.

## 1. Targets

**Parsed** (`gm/parse.py` → `RunState`):

- Real caps from `chara_info.max_*`. Taiki Shuttle: 1509 / 1416 / 1516 / 1327 / 1300 at the
  start. They rise a little mid-run (1519 / 1421 / 1524 / 1336 / 1300 by turn 55), so they
  are read on every packet and used instead of `STAT_CAPS`.
- Aptitudes (`proper_distance_*`, `proper_running_style_*`, `proper_ground_*`, 1 = G … 8 = S).
- `card_id` (chara id = card_id // 100, name from master.mdb), `single_mode_chara_id` (the
  run key), `start_time`.
- Objective race distances: `single_mode_route_race.condition_id` is a
  `single_mode_program` id → `race_instance` → `race` → `race_course_set.distance`.

**Order** (`resolve_targets`): this run's override → the character's default → the aptitude
suggestion → `config.build`. Overrides live in `runs/targets.json` (git-ignored; `targets.store`
in config, `--targets` on `gm.serve`). Every target is clamped to the run's cap.

**Suggestion** (`suggest_build`): the best distance aptitude; a tie is broken by counting
the route's objective races per distance (short ≤ 1400 < mile ≤ 1800 < middle ≤ 2400 < long);
with no objective data, `targets.distance_tie_order`.

| career | aptitudes (short / mile / middle / long) | objectives | suggestion |
|---|---|---|---|
| 3944, 3945 Taiki Shuttle | A / A / E / G | 7 × 1600 m, 1 × 1200 m | **mile** ("short/mile all A; objectives: 1 short, 7 mile") |
| 3946 Inari One | F / A / A / A | 2 mile, 4 middle, 2 long | **medium** |

Note: the brief called the first career Special Week with "C in medium". In the packets both
recorded careers are Taiki Shuttle (card 101001) with medium at E (3).

The suggestion matters for agreement: the same scorer with the old fixed `medium` build
scores 75/128 top-1 on the two-career snapshot, against 79/128 with the suggested mile build.

## 2. Marginal value: a smooth taper

`stat_weight` = `weights.stat` × taper × Fully-Charged factor × shortfall boost. Gains are
valued by integrating the weight along the gain (`StatModel.value`), so a +40 that crosses
the target is only partly full value. `gm.targets.stat_value(state, stat, delta, cfg)` is
the reusable entry point for M5's event rewards.

- **Taper** (`targets.taper`): 1 below 0.9 × target, a smoothstep down to 0.1 at 1.15 ×
  target, 0.1 after that, and a linear fade to 0 over the last 40 points before the cap.
  It never increases with the stat (tested for several target/cap pairs).
- **Fully Charged**: Power past 1300 falls to 0.2× over 50 points, whatever the target.
- **Shortfall boost**: a stat projected to finish 30% (or more) short of its target gets
  +15% weight; smaller shortfalls get a proportional share.
- **SP**: once projected SP passes the SP budget, SP drops to `sp_floor` (0.8) of its value.

Tuning on the two-career snapshot (top-1 / 128):

| setting (taper start / end / floor; boost; sp_floor) | top-1 |
|---|---|
| first draft: 0.85 / 1.08 / 0.05; 0.3 at 15% short; 0.6 | 68 |
| first draft with a step at the target (0.25 past it) | 74 |
| 0.85 / 1.08 / 0.05; no boost; 1.0 | 76 |
| 0.9 / 1.15 / 0.1; 0.15 at 30% short; 0.6 | 78 |
| 0.9 / 1.15 / 0.1; 0.15 at 30% short; 0.8 (**chosen**) | 79 |
| 0.95 / 1.3 / 0.25; no boost; 1.0 | 81 |

The steep taper lost picks because both Taiki runs kept training Guts on rainbow boards long
past the 600 target (finals 899 and 938). The chosen setting keeps the near-zero
"past the target" shape while matching the old agreement. The flatter 0.95 / 1.3 / 0.25
scores 2 more but is close to the old step at 0.25, which is what M4 was meant to replace.

Turns that changed from HEAD (full capture, ignoring t68):

| run, turn | player | before | after |
|---|---|---|---|
| 1, t71 | speed | wit (#3) | **speed** (#1) |
| 2, t63 | absorb red + guts | absorb red + power | **absorb red + guts** |
| 2, t64 | speed | power | **speed** |
| 1, t51 | race | **race** | stamina (shortfall boost: stamina 310 vs 800) |
| 2, t42 | guts | **guts** 67.2 | wit 66.7 (guts nearing 600) |
| 2, t76 | guts | **guts** | power (44.8 vs 42.6) |
| 3, t58 | speed | **speed** 91.2 | guts 88.1 |

## 3. Projection and pace

**Reference curve.** `tools/build_pace_curve.py captures` keeps the last packet of every turn
per career and averages the per-turn gains over complete careers (60+ turns seen) into
`data/pace_curve.json`: `gains[t][stat]`, SP earned per turn (spending counts as 0) and the
mean turn-1 stats. It currently holds careers 3944, 3945 and 3946.

**Projection** (`gm.targets.project`), for turn t of 78:

```
own  = (current - start) / (t - 1) × (78 - t) × shape(t)
ref  = what the recorded runs still gained in this stat after turn t
gain = w × own + (1 - w) × ref,   w = min(1, (t - 1) / projection_ramp)   (ramp 30)
projected = min(current + gain, cap)
```

`shape(t)` = the recorded runs' total gain per turn after t ÷ before t (about 2.0 early,
1.5–1.8 mid-run, 2.5 at 72 because of the finals). Without the curve file, a built-in rising
curve is used (3 + 0.21·t per stat per turn, start 120).

Leave-one-out check (`py tools\build_pace_curve.py captures --check`): each career is
projected from a curve built on the others, then compared with its turn-78 stats. Mean
absolute error per stat:

| turn | 12 | 24 | 36 | 48 | 60 | 72 |
|---|---|---|---|---|---|---|
| curve | 185 | 124 | 78 | 49 | 72 | 41 |
| fallback | 191 | 170 | 165 | 64 | 61 | 55 |

`projection_ramp` 12 → 30 halved the error before turn 24 (the run's own rate depends on a
start that the state doesn't know: the curve's mean turn-1 stats stand in for it). The
limit shows on Inari One, a medium build projected from two Taiki mile runs: wit −450 and
stamina +211 around turns 24–36, within ~50 from turn 48. More careers of other builds will
improve the early turns.

**Pace.** Reference value now = start + (target − start) × P(t), where P(t) is the recorded
runs' share of their whole-run stat gain made by turn t. "ahead" / "behind" outside ±5% of
the target.

## 4. Panel

A targets strip under the pace bar shows, per stat: the current value, a bar on a 0..cap
scale (current, projected as a lighter band, a white target tick, an orange reference-now
tick), "→ projected (± gap) · tgt · cap", an ahead / on pace / behind marker and the current
weight. There is an SP cell too (on hand, projected, budget). The header names the build,
where it came from (override / character default / suggested / config), why, and the
aptitude letters.

**Edit targets** opens the editor: a preset dropdown (fills the inputs, clamped to caps),
five stat inputs and the SP budget, plus these buttons:

- **Save targets** saves an override for this run. The "also as default for <name>" box
  saves a character default as well.
- **Use suggestion** fills the inputs from the suggestion.
- **Clear override** removes the run override.

Saving POSTs `/api/targets`, the server re-scores the latest state and pushes the new advice
to every open page.

Checked in the browser on run 3, turn 77 (scratch overrides file). Setting Power to 700 and
saving changed the header to "override (this run)" and the top pick from
"absorb red + speed" (214.2) to "absorb red + stamina" (198.9). Clear override restored 214.2.

## 5. Fixes

### 5.1 `advise failed: KeyError: 'over_target'`

A running panel re-reads `config.yaml` on every state. The M4 edit removed
`weights.over_target`, so the old code crashed. Every section the scorer reads now goes
through `_sec(cfg, section)` (a ChainMap over built-in `DEFAULTS`), and `gm/targets.py` falls
back to built-in build presets. `advise()` works with an empty config. A test drops several
keys and sections, on four example states. A panel started before this change still runs
the old code: restart it.

### 5.2 Bursts must be ready by the anchor

A Wisdom is absorbed at the start of a turn, so the tree must be full by the end of turn
A − 1. The anchor turn's own action never counts as a collection turn for that anchor.
Pacing already counted it that way (`required_doubles` excludes the pop turn, so
`reachable_anchor` needs A − t turns for a tree at turn t; a fresh tree after a pop on P
collects from P + 1). The deadline text now says so: "Red anchor turn 72 (Senior Late Dec):
tree full by turn 71, pop on 72". The panel shows "full by T71 · pop T72".

The bug was in `hold_value`. Red was held only when the anchor was within `red_hold_max`
(3) turns. In run 3 the tree was full with Red on t68. 72 was 4 turns away, so the advisor
said "Absorb RED now (+5 over hold)". The fresh tree went YYRRBBR. by t72 (race-only, its
race shard filled the tree on t73), and the 72 burst was missed.

Now Red is also held for anchor A when a fresh tree started next turn couldn't be full by
A − 1 even with doubles every turn (2 × (A − t − 1) < 8), up to `absorb.red_hold_far_max`
(6) turns. `hold_cost` still charges the lost shards against the next tree's pace.

- **Run 3 t68, now:** "Hold RED and race (+51 over absorb red + race): hold Red for turn 72
  (Senior Late Dec): a new tree can't be full by 71; next tree has slack."
- **Other turns:** t68 is the only decision in the four careers whose advice changed (t66–t72
  of run 3 are otherwise identical).
- **Existing test:** `test_red_held_only_within_red_hold_max` now checks t42 instead of t44.
  At t44 a fresh tree can't be full by 47, so it now holds.

### 5.3 Race window

`calendar.race_available(turn, debut_turn)`: no race before the debut (the first objective
race; turn 12 by default), none on finals turns 73–77, and the GM race on 78 is the only
race after Senior Late Dec. It is used here:

- `hold_cost`: tomorrow's objective race no longer counts 2 lost shards when no race can run
  tomorrow, or when tomorrow is the GM race (t77 showed "obj-next" for 78, where shards are
  worthless). `tomorrow_race_shards` decides this.
- **Parser:** `single_mode_route_race` is shared with other scenarios. Mejiro Dober's route
  lists URA-finals rows on 74 and 76 (target_type 3), where Grand Masters has no race. The
  parser now keeps objective turns only where a race can run.

The parser still follows the packet's command list (no invented races). The stat curve and
the projection have no race assumptions.

The year-end turns 24 / 48 / 72 are not always race-only. In runs 1–2 they had all 9
commands, and the year-end race ran by itself at the end of the turn. In run 3, 48 and 72
were race-only because they were also Inari One's route objectives.

## Open

- More careers of other builds in `data/pace_curve.json` (early projection for non-mile builds).
- SP spent on skills mid-run isn't tracked, so projected SP counts only SP on hand plus SP still to earn.
- The guts/stamina presets look off for how the player builds Taiki (finals ~900 guts, ~540 stamina against 600 / 800).
  They are the user's to set, per character, in the editor.
