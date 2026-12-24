# Multi-turn plan: the next turns with the insight tree

`gm/planner.py` plays the next turns with energy **and** the insight tree in the model. The older
lookahead ([report](lookahead_report.md)) sees only energy and the calendar, and named this as the
missing piece for Red pushes. Config: `planner:` in `config.yaml`. Tests: `tests/test_planner.py`.

It does two things:

- **"Next turns" card** (both advisors): one step per turn after the suggested action. In a Red
  push it runs to the anchor and shows the chance that Red is ready in time. Otherwise it shows
  four turns.
- **`push` term** (Experimental only): while a Red anchor tree is being filled, it corrects the
  price of energy by what the tree still needs. Every other turn scores as before.

## Model

Each future turn is 16 boards drawn from 300 recorded ones (`data/planner_boards.json`, built by
`tools/build_planner_boards.py`; it holds only values and icons). On each board the model takes the
best option, knowing the energy and tree that option leaves. The choice of boards is seeded, so
the same state always gives the same plan.

| Piece | Value | Source |
|---|---|---|
| Icons and values per option | whole recorded boards | independent icons were too pessimistic: x2 icons cluster, and races and outings add chances |
| Progenitors' extra shard | 60% of trainings with the card, in the wanted colour | 168 of 281 trainings |
| Failed training | no shard | the 9 short turns recorded, most of them at some fail risk |
| Energy | training −20, Wit +5, rest +50, race −15 | captures, rounded to a grid of 5 |
| Objective race | no choice, 2 shards | 89% of those recorded show x2 |
| Off-colour tree in a push | absorbed at once, then refilled | recorded runs do this |
| Red pop | +50 energy on the anchor | so energy is worth less once the tree is safe |

    push = [V_tree(e1) − V_tree(e0)] − [V_plain(e1) − V_plain(e0)]

e0 is the energy now, e1 the energy after the option. Both use the tree the option leads to. For
example, on turn 45 at 20 energy a rest gains +22 with 4 Red shards, which still need a double on
both turns left. With 7 shards it gains nothing.

## Is the forecast right?

Checked on 231 recorded push turns (49 pushes), starting from what the player actually did that
turn. Overall it forecast 81% ready and 82% were.

| forecast | turns | mean forecast | ready in fact |
|---|---:|---:|---:|
| under 20% | 18 | 5% | 28% |
| 20–40% | 8 | 30% | 38% |
| 40–60% | 14 | 50% | 93% |
| 60–80% | 25 | 71% | 88% |
| 80–95% | 53 | 90% | 83% |
| 95%+ | 113 | 99% | 91% |

- The order is right, but the ends are too sure and the middle is too low. The panel therefore
  never shows more than "90%+".
- The Brier score is 0.134, against 0.146 for always saying 82%. That is a small gain.
- Turns of one push are not independent, so the real sample is nearer 49 than 231.
- The 300 boards come from the same captures, so this is not a fully separate test.

## Does the `push` term rank better?

1,457 recorded decisions, 1,363 with a real choice (28 careers):

| advisor | term | top-1 | top-3 |
|---|---|---:|---:|
| Stable | off (shipped) | 1020 | 1284 |
| Stable | on | 1020 | 1286 |
| Experimental | off | 1025 | 1293 |
| Experimental | on (shipped) | 1027 | 1294 |

It changes 9 Experimental picks: 5 come to agree with the player, 3 stop agreeing, 1 matches
neither way. The ones that stop agreeing were near-ties (gaps up to 2.7). The largest fix is a rest
on turn 45 of a push, where the old gap was 16.6.

That is too few turns to call it better, and agreeing with the player isn't proof of a better run.
It stays in Experimental until more careers are recorded.

## Cost

About 10 ms per state on average, and under a second for the slowest push turns.

## Not modelled

- Mood, random events, infirmary timing, and which supports show up.
- Blue and Yellow Wisdoms kept for a better board. The plan absorbs them next turn.
- The turn 42 rest at 43 energy from the lookahead report. The term adds almost nothing there and
  the advisor still picks Speed.
- The fragment colour price of an option is still the one-turn estimate.

## Rebuild

```powershell
py tools\build_planner_boards.py captures     # data/planner_boards.json
```
