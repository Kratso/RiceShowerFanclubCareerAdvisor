# Lookahead (Milestone 8): energy over the next turns

The main-turn scorer is one-turn. It prices energy linearly (`weights.energy` 0.35 per point,
×1.6 below 50, ×1.3 within 4 turns of summer camp) and adds hand-made forward rules (absorb
holds, Red anchor turns, pacing). Milestone 8 adds a small forward model of the next few
turns, so the advisor can see what the calendar does to energy. Code: `gm/lookahead.py`, wired
in `gm/evaluate.py: advise`. Config: `lookahead:` in `config.yaml`. Tests:
`tests/test_lookahead.py` (18).

## Summary

Same frozen capture for every row (`--until 1796375750932575400`: 11,623 files, 20 careers,
1,140 decisions, 1,059 with a real choice). "Off" is `lookahead.enabled: false`, which gives
the same numbers as the previous commit (`32b9b48`).

| | off | on (`correction`, shipped) | on (`full`) |
|---|---|---|---|
| Top-1 agreement | 845 (79.8%) | **845 (79.8%)** | 824 (77.8%) |
| Top-3 agreement | 1006 (95.0%) | 1006 (95.0%) | 1004 (94.8%) |
| Same action, ignoring the absorb part | 853 | 853 | – |
| Absorb-or-hold on Wisdom-ready turns | 217/230 | 217/230 | 215/230 |
| `tools/compare_events.py` (advisor = player) | 382/508 | 382/508 | |
| `tools/compare_races.py` entries / continues | 51/55, 21/25 | 51/55, 21/25 | |
| `tools/compare_skills.py` final buys / mid-run / evolutions | 191/266, 68/76, 18/18 | same | |
| Cost per `advise()` | ~58 ms | +0.5 ms mean, 1.8 ms max | |

Races and skills ran on the full capture (it had grown to 55 race entries by then), on and
off back to back on the same files.

**Top-1 neither drops nor rises.** The lookahead changes the advisor's top pick on 14 of 1,059
turns: 5 come to agree with the player, 5 stop agreeing, 4 change between two options the
player didn't take. All but two are near-ties (top-two gap under 3.5 points). The two that
matter are below: turn 77 is fixed, and turn 71 of career 13 is a new disagreement the
advisor can defend.

```powershell
py tools\compare.py captures --until 1796375750932575400                      # on (config.yaml)
py tools\compare.py captures --until 1796375750932575400 --config off.yaml    # off: lookahead.enabled false
```

## The model

`lookahead.apply` gives every ranked option, plain or composite, a `lookahead` term. In
`correction` mode (shipped) the term is

    [V_cal(e1) − V_cal(e0)] − [V_flat(e1) − V_flat(e0)]

and the linear energy terms stay. Here e0 is the energy now and e1 the energy after the option,
including a Red absorb's +50. V is an exhaustive rollout over the next `depth` = 3 turns with 3
actions per turn (27 leaves, memoised), discounted by 0.9 per turn. Past the horizon, energy is
worth `terminal_price` = 0.35 per point. V_cal sees the calendar and V_flat is the same rollout
on an empty calendar, so on an ordinary stretch the term is exactly 0 and the tuned one-turn
ranking is unchanged (a test checks this).

| Piece | Value | Source |
|---|---|---|
| Main training | −19 energy (−21 in summer camp) | captures: −18.8…−19.2 (−20.6…−21.5 summer) over 1,018 boards |
| Wit | +6 energy, `wit_share` 0.8 of a main training | captures: +6.2 (+7.2 summer) |
| Rest | +50 (summer outing +40), 0 training value | scorer v2 report; rests carry fragment icons too (1,952/2,515 boards) |
| Main training's value | mean of this board's 2 best non-Wit trainings: stats + SP + hints + bond + facility + Pure Passion | the stat taper and SP budget are already in it; fragments left out |
| Fail rate | 0.022 × (50 − e) main, 0.022 × (33 − e) Wit, 0..1 | captures, per 10-energy bin: 0.11 / 0.30 / 0.52 / 0.78 at 40s / 30s / 20s / 10s |
| A failure | lost gain + `fail_mood_penalty` + a mood step | same as the one-turn `fail_risk` term |
| Forced turns | objective races, GM race (78): no choice, no energy change | `state.objective_turns` |
| Summer camp | trainings × `summer_mult` 1.15 | captures: best-two board 1.26× the 4 turns around camp in Classic, 1.08× in Senior |
| End of run | energy is worth 0 after turn 77 | |
| Held Red | +50 on the anchor turn, for a hold the scorer makes for an anchor | `hold_value` (`wait` > 0) |

Two small changes in `evaluate.py` support it. `Recommendation` carries the option's
`energy` and, for holds, `wait`. On a Red absorb composite, Red's +50 energy is now its own
term, `red_energy`, instead of sitting inside `active`; the total is unchanged.

Energy drift from random events averages +2 per turn (876 turn pairs: training +2.5, Wit +1.1,
race +2.8, outing −0.2), small enough to leave out. `jitter` (average V over e ± j) is there to
smooth the fail curve's corner; 5 and 10 were within 2 picks and it is off.

## Why `correction` and not `full`

In `full` mode the rollout replaces the linear price outright. Its first cut lost 43 picks (802):
the training value included fragments, so a rest looked far too costly. With fragments left
out it still lost 21–35 picks across discount, Wit share, depth and terminal price (best: 824).
The rollout's price has a cliff. Training at 30–45 energy costs 30–50 points because the next
turn becomes a forced rest or a coin-flip training, against the linear −10.6.

| energy | rollout: cost of a −19 training (v_train 60) | linear |
|---|---|---|
| 80 | −9.3 | −6.6 |
| 50 | −12.9 | −6.6 |
| 40 | −37.2 | −10.6 |
| 30 | −31.7 | −10.6 |

The player doesn't play that cliff. At 40–49 energy they took a main training 64 times, Wit
44 and rest 8. The tuned linear price already fits their ordinary turns. What it can't see is
the calendar, so the correction adds only that.

Sweeps (correction mode, top-1 of 1,059; off = 845). Rows marked 1.3 ran before
`summer_mult` was set to 1.15:

| change | top-1 |
|---|---|
| defaults, `summer_mult` 1.3 | 843 |
| `summer_mult` 1.0 / **1.15** | 843 / **846** (845 after a 0.1-point rounding fix moved one tie) |
| depth 2 / 4 (1.3) | 841 / 843 |
| `jitter` 5 / 10 (1.3) | 842 / 842 |
| `jitter` 5 with depth 4 / with discount 0.8 (1.3) | 844 / 843 |
| `terminal_price` 0.25 / 0.5 (1.15) | 840 / 842 |
| `weights.energy_pre_summer_mult` 1.0, dropping the hand-made pre-summer rule (1.15) | 844 |
| `push_flex` 15 / 30, Wit pays half (1.3) | 840 / 838 |
| `push_flex` 30, Wit pays nothing / all (1.3) | 843 / 828 |
| `push_flex` 30, Wit pays half (1.15) | 841 |

The hand-made pre-summer multiplier is now mostly redundant: dropping it costs 2 picks, which
is within noise. It is kept, so the shipped change stays as small as possible.

## The disagreements the one-turn view was blamed for

From `docs/scorer_v2_report.md` ("Player probably better: things the model doesn't see") and
the energy-themed gaps in the current compare:

| turn | player | advisor off → on | lookahead |
|---|---|---|---|
| c8 t77 | speed | wit → **speed** ✔ | Fixed. Energy left after the last training turn is worthless, so Wit's +6 counts for nothing (+8.3 for the main trainings). |
| c0 t41–42 | guts, then **rest at 43 energy** before the Red push (43–47) | speed → speed | **Not fixed.** Energy alone doesn't make the push special: rests carry icons, and the rollout recovers with Wit. `push_flex` 30 (a rest or Wit in the push loses the free pick of the Red / ×2 icon) makes t42's rest the top pick, but costs 5 picks elsewhere, mostly 73–74 Wit-vs-training. Off by default; needs the tree in the model. |
| c0 t50 | goddess outing at 103 energy | rest → rest | Not energy: the Red ×2 outing chain and the colour push. Out of reach. |
| c0 t67 | absorb Yellow + speed at 37 energy | hold + outing → same | Lookahead ≈ 0: the next 3 turns hold no calendar event. |
| c0 t68 | race at 18 energy (objective 70) | wit → wit | Lookahead ≈ 0. The forced turn on 70 is 2 turns out and the race costs only 15. |
| c1 t8 | rest at 86 energy for a Blue ×2 | wit → wit | Pacing (finishing the tree), not energy. |
| c13 t71 | **hold Red + rest at 21 energy**, absorb on 72 (objective race) | hold + rest → hold + race | New disagreement, advisor arguably better. The held Red brings +50 on 72: the player's rest put them at 71, the Red took them to 104 and 17 energy overflowed. The rollout sees the race (−15, no fail) and the Red's 50 together. |
| c0 t56, c2 t11, c8 t74, c18 t37 | | flipped to race / speed / power / race | Near-ties (gaps 0.7–2.5). The forced race ahead (59, 12) or summer camp (38) shifts a few points. |
| c8 t58, c13 t62, c18 t63, c3 t35 | | now agree | Near-ties, the same way round. |

## What it doesn't do (yet)

- **Red push.** `gm/planner.py` now models the tree ([report](planner_report.md)), though it does not
  change the t42 pick. The case the milestone was named for (t42) needs the tree in the forward
  model. That means which icons a rest or Wit turn gives up when the tree must take a Red or ×2
  every turn, not a flat per-turn flex price. `push_flex` is the stand-in, off by default.
- **Wisdom holds beyond Red's energy.** A held Red's +50 is placed on its anchor turn, so
  "rest now while holding Red" is priced right. Blue / Yellow holds ("the next boards matter")
  still use the one-turn `hold_value` rules: the model has no boards, only a typical training.
- **Infirmary timing.** Not modelled. A bad condition's cost over the coming turns (Practice
  Poor's fail rates, Slow Metabolism's 0 Speed) is still the one-turn heal value.
- **Mood** keeps its one-turn horizon value (`mood_change_value`). Simulating it in the
  rollout would count it twice.
- **Future boards** are one "typical" training from today's board. A strong board today makes
  future turns look strong too.

## Settings (`config.yaml`)

`enabled`, `mode` (`correction` | `full`), `depth`, `discount`, the energy figures,
`wit_share`, `rest_share`, `summer_mult`, `push_flex` / `wit_push_share` / `push_turns`, the
fail curve, `terminal_price` and `jitter`. Every key has a default in `gm/lookahead.py`, so a
partial section never raises.
