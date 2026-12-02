# Scorer v2 (Milestone 3): before / after on a recorded run

Yardstick: `tools/compare.py`. It pairs each turn's decision state with the request the
player sent (train / outing / rest / race / absorb) and ranks the player's option among
the advisor's. On a Wisdom-ready turn the options are composites: "absorb <colour> +
<action>" and "hold + <action>".

```powershell
py tools\compare.py captures --until 1796227521611554100           # the frozen snapshot below
py tools\compare.py captures --until 1796227521611554100 --detail  # every option's breakdown
py tools\compare.py captures                                         # whatever is captured now
```

**Data.** One Special Week career, turns 15–78, plus the first turns of a second career
(turns 1–11) that the capture picked up while this work was in progress. The capture is
still growing, so all numbers below come from the frozen snapshot (`--until`, 760 files,
76 decisions, 68 with a real choice). The baseline is the committed v1 scorer (HEAD
`d2cc5dc`), replayed by the same harness. The harness reads v1's absorb text to label its
Wisdom-ready options.

## Summary

| | v1 (baseline) | v2 |
|---|---|---|
| Top-1 agreement (turns with 2+ options) | 32/67 (48%) | **42/68 (62%)** |
| Top-3 agreement | 49/67 (73%) | **60/68 (88%)** |
| Same action, ignoring the absorb part | 37/67 (55%) | 43/68 (63%) |
| Absorb-or-hold agreement on Wisdom-ready turns | 6/15 (40%) | **13/16 (81%)** |

v2 counts 68 choices and v1 counts 67 because turn 78 is now a real choice: absorb Red +
race versus hold + race.

On the full capture at the time of writing (93 decisions, both careers): top-1 65%,
top-3 87%, absorb-or-hold 80%, 0 errors.

### Wisdom-ready turns

| turn | player | v1 top | v2 top |
|---|---|---|---|
| 15 | absorb yellow + speed | hold + wit | hold + wit |
| 22 | absorb red + speed | hold + speed | **absorb red + speed** |
| 27 | absorb red + speed | hold + speed (said Blue: 2–2 tie) | **absorb red + speed** (packet colour) |
| 32 | absorb blue + speed | absorb blue + speed | absorb blue + speed |
| 37 | hold + summer outing | hold + wit | hold + wit |
| 38 | absorb yellow + guts | absorb yellow + wit | **absorb yellow + guts** (3 new rainbows) |
| 44 | absorb blue + speed | hold + speed | hold + speed (absorb is #2) |
| 49 | absorb red + guts | hold + guts ("hold 12 turns") | **absorb red + guts** (missed anchor → energy pop) |
| 55 | absorb red + stamina | hold + power | absorb red + power (player's option is #2) |
| 61 | absorb red + speed | hold + speed | **absorb red + speed** |
| 67 | absorb yellow + speed | hold + wit | hold + goddess outing |
| 75–77 | hold Red + wit / speed / speed | hold | hold (free: no later tree can fill) |
| 78 | absorb red + GM race | (only option) | **absorb red + race** |
| 9 (2nd run) | absorb blue + power | hold + guts | absorb blue + guts (player's option is #2) |

## What changed

### 1. Absorbing as ranked composites (`gm/evaluate.py: composites`)

- The colour comes from the packet (`state.wisdom_color`, node 15). v1 guessed it with `max()`, and on turn
  27's B/R 2–2 tie it said Blue while the game had made Red. The colour is guessed only when no packet
  colour is available, and the absorb option is then marked "colour 50% sure".
- **absorb + action** = the action's own score (Red: re-scored at +50 energy and max mood) + the Wisdom
  level value + the colour's one-turn effect on that action:
  - **Blue**: 20 SP per support card (25 for Wit cards) plus the board SP bonus, and a hint per card.
  - **Yellow**: for each card that newly becomes a rainbow, 25% of the facility's stat gain + 6 SP.
  - **Red**: +50 energy (the part that fits), max mood, and the +35% race bonus on turns 48, 72 and 78.
- **hold + action** = the action's score + the level value one turn later + what waiting can gain − what
  holding costs.
  - What waiting can gain:
    - **Red**: the race bonus, but only if a real anchor is within `red_hold_max` turns.
    - **Blue**: a 2.5-head absorb.
    - **Yellow**: a 2-new-rainbow absorb on this turn's best training. VF: "2 = neutral, 3+ = good".
  - What holding costs: the fragments the next turn(s) would have dropped. A full tree takes nothing, and
    tomorrow's objective race would drop 2. This is scaled by the next tree's pace: the full value times
    its pressure if the next tree has no slack, 25% if it has slack, and 0 once no later tree can fill
    before turn 78.
- `Advice.absorb` (the panel banner) is now written from the top composite, for example: "Absorb RED now,
  then guts (+14 over hold + guts): Red +24 energy; red 3 for the year-end race on 72."

### 2. Bugs

- **Crash**: Blue ready, no training enabled, slack ≤ 0 → `best.id` on `None`. The old `absorb_advice` is
  gone. Composites are built from whatever is enabled (tests: no trainings at all, and an objective-race
  turn).
- **Red after a missed anchor**: on turn 49, v1 said to hold Red for 12 turns, until the "latest 2nd
  burst" deadline. Red is now held only for a real anchor (48 / 72 / 78) within `red_hold_max`. Otherwise
  it is an energy / pacing pop.
- **Unreachable anchors** (found by the harness, `gm/pacing.py: reachable_anchor`): on turn 45 an empty
  tree can take at most 6 shards before 48, but v1 still treated it as the Red anchor tree at pressure
  2.5. Pacing now skips an anchor the tree cannot fill in time and plans for the next one.

### 3. New value terms

| Term | Where | Notes |
|---|---|---|
| Wisdom level value by turn | `wisdom_level_value` | Remaining training turns × 0.75 × typical training (50) × the extra training bonus %, plus the goddess's own level effect (`wisdom.effect_per_pct`). A goddess at level 5 is worth 0. |
| End thresholds | same | Year-end gate (level ≥ year number by 24/48/72), the first goddess at 4 or 5 by the turn-77 event, levels summing to 12, all three at 3+. |
| Fragment progress | `expected_wisdom_value` | Uses the expected value of the Wisdom being built (above + 30 for its one-turn effect) instead of a flat 160. |
| Fragment colour | `colour_values` | Σ ΔP(colour) × that colour's Wisdom value + a plan premium for the target + the Red race bonus on a reachable anchor tree. It replaces v1's flat `colour_premium × red_anchor_mult`, which kept chasing Red when Red was already at level 5 (turn 64). |
| Races | `race_value` | Objective races, plus fans while behind `races.fan_goal`. |
| Facility progress | `facility_value` | Trainings below Lv5, outside summer camp. Parsed from `command_info_array[].level`. |
| Rest / outing / race energy | `nominal_energy` | From `config.yaml` (`nominal_energy`). |
| Goddess outing gains | `nominal_gains` | Expected stats and SP of the Progenitors outing (390). |
| Progenitors extra shard | `fragments.ancestors_extra_prob` | Expected value, 0.5. |

## Evidence from the capture

- **NPC partners are not Blue heads.** After every Blue absorb (turns 32 and 44, and turn 9 of the second
  run), `tips_event_partner_array` listed every support card on every facility and never an NPC (101+).
  Realised SP: turn 44 speed with 1 card + NPC 102 gave +20. Turn 9 power with 2 cards gave +40. Turn 32
  speed with 3 cards gave +51, a little under 60: maybe a cap or a per-card difference. **VERIFY** with more
  Blue absorbs.
- **Progenitors' extra fragment.** 5 of the 12 trainings with Progenitors on the facility gave one fragment
  more than the icon. No training without Progenitors ever did. The goddess outing (390) gives only its
  icon's fragments, whichever goddess is chosen.
- **Energy of actions the packet doesn't preview** (decision → next turn): rest +50 (twice), summer outing
  +40, race −15 (once −20), objective race 0, goddess outing +44 / +31 / +50 (and +1 at 103 energy). The
  goddess-outing nominal went from 10 to 40.
- **Year-end races run on their own.** `venus_race_history_array` records races 6, 11 and 18 on turns 24,
  48 and 72, even though the player trained on 48 and rested on 72. So the +35% Red bonus applies to
  whatever action is taken on an anchor turn. All facilities gained a level one or two turns after each of
  these races.
- **Yellow** (post-absorb previews): 3 new rainbows on guts gave +60% stats and +23 SP (t38). 2 new on
  power gave +100% stats and +10 SP (t67). 1 new gave +25–60% (t15).

## Tuning (all in `config.yaml`, each with a comment)

| Key | v1 → v2 | Why (strategy rule) |
|---|---|---|
| `fragments.colour_premium` | 120 → 40 | The level value now carries the plan's per-colour reasons (gates, all-3, sum-12, level 4/5), so the premium only breaks ties. At 120 a single slot-1 shard of the plan colour beat a strong training (t50: rest at 103 energy; t56: race over a 68-stat speed). That goes against VF's "pacing beats colour preference". |
| Yellow wait value | 2.5 rainbows × typical 50 → (min − 1) = 2 rainbows × this turn's best training | VF: 2 new rainbows is neutral and 3+ is good. A fixed 50 overvalued waiting late in the run, when the best training was 30. |
| `fragments.hold_slack_mult` | new, 0.25 | VF: "positive slack → a 1-turn hold is OK". A hold only really costs pace when the next tree has no slack. |
| `nominal_gains.outing:goddess` | new, 15 stats / 10 SP | Measured +0..+71 stats and +0..+35 SP per turn, but two of the four turns had other stat events mixed in. At 30/20 it outranked the strong trainings the player took. |
| `absorb.red_race_bonus` | new, 70 | About 40–50 stats + SP from the +35% race rewards (plan doc). |

Nothing was tuned to a single turn. Each change follows a strategy rule above, and the tests check those
rules rather than the run's numbers.

## Remaining disagreements

Gap = advisor's top score − the score of the player's option.

**Advisor probably better**

- **t15: absorb Yellow with 1 new rainbow per facility.** VF's 3+ rule says wait. The pace was relaxed
  (slack 27), and Yellow 1 before turn 24 was still reachable next turn. The gap is small (10).
- **t44: absorb Blue with 1 head** (1 card + an NPC). The SP confirmed it was worth +20. The turn-48 anchor
  was already out of reach whether the player absorbed or not, so the hold cost little.
- **t67: absorb Yellow + speed at 37 energy** (speed had a 17% fail rate). The 2 new rainbows were on
  power, not speed. The advisor holds, takes the goddess outing for energy, and absorbs on a better board.
- **t68: race at 18 energy** (it ended at 3). This was not an objective race (those were 66 and 70). The
  advisor picks wit, which costs no energy.
- **t52 / t57: wit over a 41–51-stat speed** with similar fragments. The model has no reason to prefer wit
  there.

**Player probably better: things the model doesn't see**

- **t41–42: guts with hints, then rest at 43 energy** before the Red-anchor push. The advisor trains speed
  at a 14% fail rate. The energy price and fail penalty are flat, with no lookahead to the next turns'
  energy needs, which is a Milestone 4 (simulator) topic.
- **t50: goddess outing at 103 energy** (it took Red x2 at slots 1–2, toward Red 5). The advisor prefers
  rest for a Yellow x2 colour anchor, which is also odd at full energy. The player's Red push gave Red 5 by
  turn 61. The goddess-outing chain is valued only at a nominal figure.
- **t8 (2nd run): rest at 86 energy for a Blue x2** at slots 7–8, which completed the tree on the next
  turn. The advisor's wit with Progenitors (bond) is close. The player was finishing the tree, a pacing
  call the slack model treats as relaxed.

**Close calls (gap < 10):** t24, t54, t55, t56, t63, t69, t71, t72, t74, and t2, t7, t9, t10 of the
second run. These are mostly a choice between two similar trainings.

**Run-level note.** The run ended at B3 / R5 / Y3 = 11, one short of the sum-12 threshold. The turn-74 tree
was Red with Red already at 5, so its pop on 78 added no level. v2 values a Red Wisdom at level 5 only for
its race bonus, so from turn ~64 it leans toward a Blue or Yellow tree for sum-12.
