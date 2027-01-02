# Stable promotion and Rae pacing

**Use the previous Experimental as Stable in the workspace. Keep Rae pacing in Experimental.**
The promoted policy improved both rank and progress toward saved builds on average in both replays.
Rae pacing produced the highest overall rank estimate, but trailed the promoted policy on the saved
builds when starting at T1. The uncertainty on that difference includes both benefit and harm.

This is a reversible choice for the next round of play. A release decision still needs real, comparable
finishes. The [runner benchmark](../tools/runner_benchmark.py) calls for assigning the policy before seeing the
opening board, balancing comparable setups, keeping shopping consistent and counting restarts and
failures. The archive cannot establish success per start, skill fit or results in matched races.

## Finished runner estimates

Each row compares the same careers with the same six seeds. Higher is better in every row.
The [approved scoring method](../tools/runner_quality.py) gives full weight to deficits and quarter credit to
surplus above each of the five stat goals. Attainment is 100 at the requested line. Combined averages
(rank − 23,000) / 1,000 and (attainment − 100) / 3. Only saved goals qualify for the build metrics.

| Start and metric | Careers | Original Stable | Promoted Stable | Experimental with Rae |
|---|---:|---:|---:|---:|
| Original split · rank | 43 | 22,457 | 22,656 | 22,799 |
| Original split · rank with saved goals | 11 | 21,631 | 21,870 | 22,057 |
| Original split · attainment | 11 | 90.21 | 90.55 | 90.99 |
| Original split · combined | 11 | −2.317 | −2.139 | −1.973 |
| T1 · rank | 46 | 22,440 | 22,740 | 22,812 |
| T1 · rank with saved goals | 16 | 22,201 | 22,604 | 22,504 |
| T1 · attainment | 16 | 91.11 | 91.95 | 91.61 |
| T1 · combined | 16 | −1.881 | −1.540 | −1.646 |

The original split starts at the first visible disagreement between the two historical policies.
Every archived field for the three reference branches, including logged play, matched the
[original run](../tools/runner_rollout.py). T1 includes all available complete tapes and exposes the
Junior decisions missed by late splits. The samples overlap. They are separate checks on the
same archive and should not be pooled.

| Change | Mean rank difference [95% interval] | Careers higher | Saved combined difference [95% interval] | Careers higher |
|---|---:|---:|---:|---:|
| Promotion at split | +199 [−26, +421] | 27/43 | +0.177 [−0.229, +0.575] | 7/11 |
| Rae vs promoted at split | +143 [−33, +333] | 23/43 | +0.167 [−0.115, +0.555] | 6/11 |
| Rae vs original at split | +342 [+105, +577] | 30/43 | +0.344 [−0.045, +0.788] | 9/11 |
| Promotion from T1 | +299 [+52, +551] | 36/46 | +0.341 [+0.037, +0.640] | 14/16 |
| Rae vs promoted from T1 | +72 [−126, +294] | 21/46 | −0.106 [−0.394, +0.154] | 5/16 |
| Rae vs original from T1 | +371 [+127, +645] | 32/46 | +0.235 [−0.122, +0.618] | 11/16 |

Each career gets one vote based on its six-seed mean. Seven at the split tied on rank for Rae vs
promoted. Intervals use 5,000 crossed bootstrap samples of careers and shared seed columns.
They describe sampling variation within the simulator. The logged-action control missed real
final rank by 1,491 points on average in absolute terms at the split and 2,418 from T1.
The simulation shares recorded layouts and approximate race rewards, assumes completion and
values unspent SP at two rank points each. It does not simulate independent shopping or evolutions.
The fixed T24 Red increment of 36 total stats and 48 SP is a model assumption.

### Where the build tradeoff appears

Mean points short of each saved goal from T1, with surplus clipped to zero. Lower is better.

| Policy | Speed | Stamina | Power | Guts | Wit |
|---|---:|---:|---:|---:|---:|
| Original Stable | 78.8 | 30.6 | 181.6 | 109.0 | 121.5 |
| Promoted Stable | 68.5 | 27.0 | 165.1 | 103.3 | 113.4 |
| Experimental with Rae | 73.3 | 28.1 | 178.4 | 106.9 | 108.4 |

Power is the largest regression against promoted Stable. The average deficit increased by 13.3 points
and grew in 11 of 16 careers. Wit improved by 5.0. Rae still trailed on attainment when surplus credit
varied between 10% and 50%, and on combined when rank weight was 25% or 75%.

## Year-end checks from T1

The three policy columns each use 46 careers × 6 seeds. The final column shows the 46 actual
player histories once each, for context. They have no randomized advisor assignment.

| Check | Original Stable | Promoted Stable | Experimental with Rae | Recorded |
|---|---:|---:|---:|---:|
| VF Junior · 3 uses + 4 shards or better | 73.6% | 70.3% | 82.6% | 76.1% |
| Charles Classic · Speed 900, Power 600, Wit 600 | 26.8% | 31.2% | 33.7% | 19.6% |
| Charles with optional Stamina + Guts ≥ 1,000 | 0.4% | 0.4% | 0.7% | 2.2% |
| Junior uses | 3.08 | 3.08 | 3.19 | 3.15 |
| Total uses | 11.66 | 11.68 | 11.92 | 12.57 |
| At least 4 uses by T24 | 9.1% | 8.7% | 19.2% | 15.2% |
| At least 8 by T48 | 16.3% | 15.2% | 27.9% | 45.7% |
| At least 12 by T72 | 14.5% | 15.2% | 30.4% | 58.7% |
| At least 13 by T78 | 8.3% | 8.0% | 18.8% | 56.5% |
| Met all four use thresholds | 2.2% | 1.8% | 7.2% | 10.9% |
| Red on T24 | 2.5% | 2.2% | 18.8% | 4.3% |
| Red on T48 | 63.0% | 66.3% | 64.5% | 58.7% |
| Red on T72 | 70.3% | 71.4% | 69.6% | 82.6% |
| Red on T78 | 50.7% | 51.4% | 51.1% | 84.8% |
| Red on all four | 0.4% | 0.4% | 3.3% | 2.2% |

Rae beat promoted Stable on VF's check by 12.3 percentage points [3.6, 21.4].
The difference on Charles's core goals was +2.5 points [−10.1, 15.2].
Only 20 of 276 Rae continuations reached every use threshold. All three simulations
fell well short of the observed frequency of 13 uses and Red on T78. Treat those rates
as diagnostics for the simulator and avoid projecting them onto live play.

Rae added 0.24 uses on average [0.07, 0.39] and 16.7 percentage points of Junior Red
[8.0, 26.4] versus promoted Stable. Later Red rates were slightly lower. The simulator scores
each year-end scenario race separately from the player's action. A route objective can still force racing.

[Rae's guide](https://www.youtube.com/watch?v=IKOTj-OBm2E) and the [earlier replay](../tools/rae_pacing.py) informed the trial. It aims for
four uses per year and one final use, leaves the first two timings flexible, aims for a third use
by T18 and reserves Junior Red after three uses. A ready tree is unspent. Guides can sometimes
add a third fragment on top of a double. Future eligible trainings only establish a possible path.

Both modes count confirmed activations beyond level five independently of goddess levels.
Replaying all 3,588 turns of 46 complete tapes, including repeated refreshes, reproduced 578
logged activations and all year starts. Of those activations 31 exceeded a level cap. Missing
history with a capped goddess gives a lower bound. Reports omit uncertain Wisdom checkpoints
and exclude uses made on T25, T49 or T73 from the preceding year. Experimental uses observed
year starts when available and falls back to the original 3 and 7 when missing.

## Reproduce

Use the matching local runner tapes, saved goals, paired reference archive, NumPy and master database.
The public repository includes aggregate results only. For a fresh local study, run
`tools.runner_capture`, `tools.runner_targets`, `tools.rollout_capture` and
`tools.runner_rollout --seeds 6` as Python modules in order. This replaces the local benchmark
inputs. Keep a copy of the original snapshot if you want to compare against it later.
The first two commands generate reference and candidate outcomes. Verification replays the
promoted defaults and gathers year-end checks. The summary validates pairing and the reference archive.

```powershell
.venv/Scripts/python -m tools.promotion_benchmark
.venv/Scripts/python -m tools.promotion_benchmark --candidate
.venv/Scripts/python -m tools.promotion_benchmark --verify
.venv/Scripts/python -m tools.promotion_benchmark --summary
```

In the [full results](promotion_benchmark.csv), the frozen labels `stable`, `experimental` and
`candidate` mean original Stable, promoted Stable and Experimental with Rae respectively.
The [comparison code](../tools/promotion_benchmark.py) leaves raw career data under the local build folder.
For rollback set `stable_wisdom: false` in config.yaml. Set `pacing.rae` to false to restore
the previous Experimental policy in that slot. Neither option disables the shared count correction.
