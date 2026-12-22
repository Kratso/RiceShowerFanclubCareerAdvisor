# Exploration: live SP optimizer for rating and Team Trials score

Status: phases 1, 2 and 4 are built, with the live part of phase 3 (2026-12-12). See
[Status](#status-2026-12-12) for what shipped and how it differs from the design. The sections
before it are the original exploration. Follows the planned feature in
[rating_plan.md](rating_plan.md). Sources: the reference optimizer (daftuyda.moe/optimizer, its
scripts read for the method), GameTora's TT scoring article, master.mdb's `team_stadium_*`
tables, and the 7 Team Trials sessions (35 races) in `captures/`.

## What the two objectives are

**Rating** (built): each skill is worth `skill_data.grade_value` × the best aptitude multiplier
of the distances / styles it names. A ◎ / gold replaces its lower tier. The final screen already
runs this knapsack (`gm.rating.option_values` + `gm.skills.plan(values=...)`).

**Team Trials score** is a different objective. A skill's effect doesn't matter, only whether it
**activates**. From master.mdb `team_stadium_raw_score` (it matches GameTora):

| Score | Points |
|---|---|
| white skill activation (id 57; ○ and ◎ both) | 500 |
| gold skill activation (id 56) | 1,200 |
| unique skill (ids 26-55), by level and stars | 1,500-3,000 |
| placement (ids 60-71), 1st … 12th | 10,000 … 2,000 |
| winning margin, good positioning, strong start, dark horse, beating the course time | up to 5,000 each |
| rushed (ids 23-24) | −500, then −100 per second |

On top of these come bonuses (`team_stadium_score_bonus`): the opponent bonus (id 2), up to
**+200%**, the support-card bonus (id 8, ~10%), the ace +10% and the win streak +N%. They scale
every line the same way, so they don't change which skills are best.

Consequences for the optimizer:

- A **◎ adds nothing** in TT: it scores 500 per activation like its ○, unless it fires more
  often. A gold over its white adds 1,200 − 500 = 700 per activation. TT values only the top tier
  of each group, like the rating, so the same telescoping steps work.
- What counts is **expected activations × points per SP**. Cheap whites that always fire
  (passives with no condition, skills for the run's own distance / style) beat expensive golds
  with narrow triggers.
- **Wit** gates most skills: activation chance ≈ max(1 − 90 / Wit, 20%). Passives with fixed
  conditions (season, weather, course, ...) skip the roll.
- **Rating still pays off in TT, indirectly.** A member's TT evaluation is its rating × an
  aptitude rate for its slot (`team_stadium_evaluation_rate`: S 102%, A 100%, B 90%, ...). The
  team's total decides two things:
  - **The opponents you're offered.** The opponent bonus grows with *their* evaluation. In the
    captures (team ~349k) it went from +179.1% against 352,165 to +182.9% against 354,778:
    about +1.4% per 1,000 evaluation, still under the +200% cap
    (`team_stadium_score_bonus` id 2). A higher rating reaches higher-rated "punching bag"
    accounts (high evaluation, weak teams) that are used to farm points: easy wins with a big
    bonus.
  - **Team Rank** (the total evaluation) gives rewards outside the TT score.

  So rating and TT activations are two objectives that both matter. Rating works through
  matchmaking and Team Rank, activations through the score in each race. That's why phase 4's
  mixed objective is worth having, and why the TT list should show what it costs in rating.

## How the reference optimizer does it

- **Activation rate per skill**, from a simulator calibration file (346 skills × course category
  × style, GlobalSim, ~276k races, no Wit roll). When that's missing it uses a heuristic from the
  condition text: timing / breadth / scenario scores, penalties for strict triggers
  (`order==1`, `is_overtake`, `blocked_*`), and course frequencies of the TT pool (share of
  right-handed tracks, slopes and distances per category; season / weather / ground marginals).
- **Expected value** = activation rate × 12 (gold) or 5 (white), times the Wit roll. A group
  knapsack over purchase paths (○, ○+◎, ○+gold, evolutions replace the gold) with a
  lexicographic objective: expected value, then total value, then activations, then rating.
- **Inputs:** SP budget, Fast Learner, track / distance / style aptitudes, Wit, the skill list
  with costs and hint levels (typed in, or imported from a career turn / screenshot).

It's a one-off calculator at the end of a career. We can do more, because we see every turn.

## What the advisor already has

| Need | Here |
|---|---|
| Skills on offer, prices after hints, Fast Learner, tier chains | `gm.skills.options` (Milestone 7) |
| Activation conditions per skill | `master.skill_meta[sid].condition` (494 buyable skills; the keys used are mostly `running_style`, `phase_random`, `distance_type`, `order_rate`, `phase`, `track_id`, `ground_type`, `order`, …) |
| The run's distance / style / ground, and the TT goal | `targets.Goal` (`tt` is already a goal kind) |
| Wit and SP at T78 | `StatModel.lines["wit"].projected`, `sp_projected`; exact in the final phase |
| Knapsack with a value function and tier replacement | `gm.skills.plan(values=...)` |
| **Real TT results** | the captures: `race_start_params_array` (each runner's skills, stats, aptitudes, style) and `race_result_array` (`race_scenario` replays, and a `score_array` per runner with the count per score id: 4 gold activations, 8 white, …) |

The last row is the big advantage. The captured TT races show which of *your* trainees' skills
fired in real races. Per runner, `score_array` gives gold / white activation counts. The
`race_scenario` replay (which we already decode for finish orders, `gm.racelist`) ends with an
event list. Community decoders read skill activations from it, but **we haven't decoded it
yet**: check that first. Once decoded, it gives activations per skill.

## Design

### 1. Activation model (`gm/activation.py`)

`p_activate(sid, distance, style, ground, wit) -> (rate, source)`, in three layers:

1. **Fixed conditions, enumerated exactly:** `distance_type`, `running_style`, `ground_type`,
   `track_id`, `rotation`, `slope`, `is_basis_distance`, season / weather / ground condition
   against the TT course pool. The pool comes from master.mdb (`race_course_set`) plus the TT
   race list; we'd write it once to `data/tt_courses.json`.
2. **Positional / random triggers, by heuristic:** `phase_random`, `order_rate`, `corner`,
   `is_lastspurt`, … A table of base rates per condition key, tuned on step 3. Strict triggers
   (`order==1`, `is_overtake`, `blocked_*`, `change_order_onetime`) get low rates.
3. **Calibration from captures:** a `tools/tt_activation.py` that decodes the skill events of
   every captured TT race. It writes per-skill activations / races-run to
   `data/tt_activation.json`. Wherever there are enough samples, that rate replaces the
   heuristic one. It is the player's own data, so it covers their decks and opponents.

The Wit roll goes on top, except for fixed-condition passives.

### 2. Values and lists (`gm/skills.py`)

- `tt_values(opts, state)`: the expected points per option, telescoped over tier chains like
  `rating.option_values`. Step = p(top) × points(top) − p(lower) × points(lower).
- `SkillAdvice` gets `tt_plan`. The goal's kind picks the default list (`tt` → TT, `cm` / `loh` →
  the current activity value). A `skills.objective` setting (or a panel toggle) picks
  activity / rating / TT / a weighted mix: `w·activity + (1−w)·rating`, each normalised by its
  best list.

### 3. Live during the run

Each turn: the three lists at the **projected T78 SP** (already computed for the activity list)
and their totals ("rating list ≈ UG7, TT list ≈ 9.8 expected activations"). Two additions
make it more than a T78 calculator:

- **Expected hint discounts:** a skill a deck card can still hint (`card_hint_skills`) costs
  `E[price]` by T78, not today's price. That changes what's "cheap".
- **Buy-now** uses the chosen objective. The existing rule (hint 4+, near a scenario race,
  Ramonu) stays. A skill only gets bought early if it's in the objective's list.

The final screen gets a third column (or a toggle) for TT when the goal is TT.

### 4. Validation

- `tools/compare_tt.py`: for each captured TT runner, predicted expected activations (gold /
  white) vs the counts in `score_array`. The gate: the mean error per runner under 1 activation.
- The existing `compare_skills.py` numbers must not drop for CM / LoH careers.

## Phasing

1. **TT score model + captures tool** (`gm/activation.py` layers 1-2, `tools/tt_activation.py`,
   `tools/compare_tt.py`). It's useful on its own: "what actually fires for you".
2. **TT list in the final screen**, when the goal is TT.
3. **Live objective lists + hint-aware prices + buy-now by objective.**
4. Mixed objective in TT points per session (rating converted at the rate `tools/tt_stats.py`
   measures), with a slider to override it.

## Status (2026-12-12)

Built: phases 1, 2 and 4, and the live part of 3. Not built yet: hint-aware expected prices,
and a slider for the rating rate (it can be set in `config.yaml`).

- **Replay skill events, verified.** `gm.racelist.skill_events` decodes `race_scenario`'s event
  list: type 3 = a skill (horse index, skill id). Per runner, gold / white events match the
  score lines' 56 / 57 counts exactly.
- **Activation model** (`gm/activation.py`). It differs from the design above in three ways:
  - The course pool is the courses of the captured TT races (35 races: 7 per slot), because
    master.mdb has no TT race list. A course the captures never had gets a small share.
  - The calibration counts every runner of every captured race: ours, the opponent's and the
    NPCs. That is 5,885 runner-skill observations for 430 skills, not just our 105. Each
    observation is weighed by that runner's Wit roll.
  - The rate is (share of the slot's courses where the fixed conditions hold) × (trigger rate:
    a prior by condition key, pulled toward the observations with a weight of 4) × the Wit roll
    when the skill has `activate_lot`.
  - Rebuild it with `py tools\build_tt_activation.py captures` (`data/tt_activation.json`).
- **Validation** (`tools/compare_tt.py`, leave one session out, 105 runner-races):

  | | gold: bias, mean abs. error | white: bias, mean abs. error |
  |---|---|---|
  | condition prior only | −0.71, 0.87 | −1.39, 1.67 |
  | with the captures | −0.21, 0.59 | −0.44, 1.03 |

  Gold is under the gate of 1 activation per runner. White is at the gate. It undercounts a
  little; most of the remaining error is races where a runner is boxed in or in front.
- **TT objective** (`skills.tt_values`): an option's step is (TT points per session from its
  activations × (1 + opponent bonus + support bonus)) + (its rating step × points per rating).
  Only the top tier of a group counts, like the rating. The rates come from
  `runs/tt/summary.json` (`tools/tt_stats.py --out`) when there is one, else the measured
  defaults (+180%, +28%, 4.4 points per rating point). `skills: tt:` in config.yaml overrides
  them.
- **Lists.** When the goal is `tt`, the end-of-run list and buy-now use the TT objective.
  The Skills card has a toggle between the goal's list and the rating list, live every turn,
  with each list's rating gain (and TT points per session for a TT goal). The final screen
  shows TT points per session per row and per list for a TT goal.
- **What it says today.** In a replayed career with a mile / Pace Chaser TT goal, the TT list
  gave ≈50,100 TT points per session against the rating list's ≈46,400. The rating list was
  +319 rating ahead (UF vs UG9). On the measured rate, a rating point is worth less than the
  activations it gives up. Rate maxxing still makes sense for Team Rank and matchmaking.

## Open questions

- **Rating vs activations: measured, not guessed.** `tools/tt_stats.py captures` (`gm/ttlog.py`)
  turns every captured TT session into a log (`runs/tt/sessions.jsonl`). The log keeps our
  evaluation, the offered opponents' evaluations and strengths, the applied bonuses, scores and
  activations per runner, and nothing that identifies an opponent. Re-run it as new units join
  the team and more sessions get played: the numbers firm up as the evaluation changes.

  Today (7 sessions, all at team evaluation 348,834):

  | Measure | Value |
  |---|---|
  | opponent bonus | +1.44% per +1,000 opponent evaluation (179.1% … 182.9%) |
  | offered opponents vs our evaluation | strength 1: +4,448 · strength 2: +1,024 · strength 3: −3,757 |
  | our runners' base score | ≈306,600 per session; skills are 54% of it |
  | activations per runner and race | 3.9 gold, 9.4 white, 0.7 unique |
  | **+1,000 evaluation** | **≈ +4,400 points per session** (if the offers keep their gap) |
  | one white skill that always fires | ≈ 500 × (1 + 1.8 + 0.28) ≈ 1,540 points per session |

  So **+1,000 rating on one unit ≈ 2.9 always-firing whites**. A white worth +239 rating is
  worth ≈ 1,050 points per session through evaluation alone, close to what its activations earn.
  That gives the mixed objective a common unit: **TT points per session**, with rating converted
  at the measured rate. No hand-picked weight is needed; the slider becomes an override.

  Still to confirm as data comes in: that the offered opponents keep their gap when our
  evaluation changes (`offered_gap` needs sessions at several evaluations), and how the
  session score moves with our evaluation (`score_per_1000_self_eval`).
- **Calibration data:** the reference tool's simulator file would give good rates from day one.
  It has no licence on the page, so using it would need the author's OK. Our own captures plus
  course enumeration avoid that, but start with a heuristic for positional triggers.
- **Sample size:** 35 captured TT races (7 sessions) is enough for aggregate checks, not for
  per-skill rates on rare skills. More TT sessions captured with Rice Shower Advisor running would help;
  it already saves them.
- **TT slot per trainee:** a TT team has five slots (sprint, mile, medium, long, dirt). The run
  goal's distance is assumed to be the slot. Should a career also be able to target "best
  slot for these aptitudes"?
