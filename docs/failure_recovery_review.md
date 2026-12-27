# Training failures and recovery

## What happened on failed training

The local app archive had 6,221 training requests with a matching board and result.
Summing the displayed failure probabilities predicts 70.56 failures. There were 74.

| Displayed risk | Attempts | Expected failures | Observed failures |
|---|---:|---:|---:|
| Zero | 5,511 | 0 | 0 |
| 1–9% | 420 | 16.26 | 13 |
| 10–19% | 184 | 25.45 | 28 |
| 20% or higher | 106 | 28.85 | 33 |

Across failed attempts, 102 support appearances had a readable bond below 100
before training and a readable result. None gained bond. Both modes now multiply
training bond and Blue's additional hint bond by the success probability.
Red uses the risk after its refill.

## Comparing changes

Replay the default Stable advisor using `gm.runlog.turn_decisions` and
`gm.runlog.evaluate` with the planner display disabled. Include turns before 77
with less than 60 energy, an enabled training, no mandatory race, multiple choices
and a ranked player action. Count a match only when the action and Wisdom timing
agree. A near tie is a gap below five points and includes exact matches.

For a sensitivity check on 2,788 app decisions, rerank the original scores with
the expected loss of ordinary training bond and vary one additional term.
These estimates hold downstream ranking rules fixed. The energy adjustment
uses the signed energy contribution after overflow, skipping Red activations.

| Additional change | Exact | Within five | Picks at ≥20% risk |
|---|---:|---:|---:|
| None | 1,790 | 1,959 | 127 |
| Extra failure cost of 25 × risk | 1,795 | 1,958 | 95 |
| Extra failure cost of 50 × risk | 1,797 | 1,956 | 68 |
| Energy weight +25% below 40 | 1,826 | 1,995 | 103 |
| Energy weight +25% below 50 | 1,836 | 1,998 | 102 |
| Energy weight +50% below 50 | 1,847 | 2,021 | 79 |

Players took 105 high-risk trainings. The 25% adjustment below 50 improved
agreement while keeping high-risk picks close to that frequency. It also
matches Experimental's existing low-energy adjustment. Keep the existing
failure penalty. The larger recovery adjustment discouraged more risky
training than the recorded choices support.

## Final replay

| Archive | Decisions | Exact before → after | Within five before → after |
|---|---:|---:|---:|
| Installed app | 2,788 | 1,796 → 1,836 | 1,958 → 1,997 |
| Workspace | 550 | 381 → 385 | 421 → 419 |

These are full scorer runs using report gaps rounded to tenths. In the app archive,
46 of 172 careers gained matches, 19 lost matches and 107 stayed level. The number
of high-risk recommendations fell from 142 to 102. The workspace sample covers
27 careers. Archive counts are separate because capture sets may overlap.
Agreement measures player preferences on recorded boards. It cannot predict how
choosing a different action would change later boards or the final score.

## Follow-up after the six v0.17.3 reports

The installed archive supplied 8,765 decisions and the workspace supplied 1,457.
Replay Experimental with the installed configuration and Stable with the workspace
configuration. Disable the planner display while retaining its configured scoring.
Use non-mandatory boards before turn 77 with enabled training, multiple actions
and a ranked player choice. Rerank the resulting options with each change in
isolation. Count exact matches including Wisdom timing.

| Test | Installed Experimental | Workspace Stable |
|---|---:|---:|
| At most 25 energy short of full | 2,375 / 2,991 | 355 / 453 |
| Reduce positive rest fragment credit 25% when over half the energy would overflow | 2,368 | 353 |
| Apply the same rule to both rest and outings | 2,366 | 351 |
| At least one training with ≥20% risk after any Wisdom activation | 660 / 1,059 | 151 / 236 |
| Subtract 25 × failure probability on those risky options | 658 | 149 |
| Multiply positive lookahead by success probability on those risky options | 662 | 151 |

The overflow test excludes Red activations. On the high-energy boards, Experimental
recommended 16 rests wasting over half the recovery and players chose 23. Ten of
the 16 agreed. On the risk boards it recommended 101 risky trainings and players
chose 105. Discounting positive lookahead changed just three top picks across the
two archives. That small sample does not establish that the expected refill is
lost on failure. Keep the existing weights.

In the disputed overflowing rest, only 23 energy fit and fragments contributed
127.2 points. Cutting fragment credit by a quarter would promote Wit while the
player chose Stamina. On the 32% Stamina board, the held Red refill explains
the positive lookahead. Stamina led a race by 4.45 and the Goddess outing by
14.975. Discounting the lookahead by failure probability promotes the race.
