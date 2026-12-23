# Packet schema: Grand Masters on the Steam Global client

Worked out on 2026-12-02 from a real career, captured with CarrotBlender, and checked against the
game's own `master.mdb`. The first pass used 96 responses (turns 15–32). Milestone 2 re-checked
everything on the full capture: 257 responses, turns 15–68, ten Wisdom absorbs, both summer camps,
five objective races, the Junior year-end race, outings, rest and event chains.
`gm/parse.py` implements this page. `py tools\replay.py captures` prints one line per turn and
parses every response with 0 errors.

Status marks: **confirmed** (checked on the captures), **VERIFY** (still open).

## Transport

CarrotBlender sends UDP to 127.0.0.1:17229. Each server exchange arrives as four datagrams:
the plaintext request, the encrypted response, then the key and the IV (always the fixed pair
compiled into the DLL). `capture/carrotblender.py` decodes them, and `--save` writes
`<ns>R.msgpack` (response) and `<ns>Q.msgpack` (request) files. Both are **plain msgpack**, with
no 170-byte CarrotJuicer prefix on the requests. The response is `{response_code, data_headers, data}`.

Scenario id: `data.chara_info.scenario_id == 5`.

### Which responses are decision points

The parser returns a `RunState` only when `data` has both `chara_info` and `home_info`.
Everything else returns None ("skip" in the panel): event choice previews (`choice_reward_array`;
since Milestone 5 the packet sources re-emit the event state with them, see "Events" below),
race replays (`race_start_info`/`race_scenario`; Race Watch and the continue advice read these,
see "Outside the career turn"), and the race continue/result screens (`chara_info`
+ `venus_data_set` with no `home_info`). Event responses (with a pending `unchecked_event_array`)
are full states and parse normally.

### Requests (`*Q.msgpack`), confirmed

| Request | Action |
|---|---|
| `{command_type: 1, command_id: 101…106 / 601…605, …}` | train |
| `{command_type: 3, command_id: 0, command_group_id: 301/304/390, select_id}` | outing. 390 is the goddess outing from the Progenitors card; `select_id` = goddess chara_id |
| `{command_type: 7, command_id: 701}` | rest (energy 43 → 93) |
| `{program_id: N, current_turn}` | enter race N (the race list opens through home command 401) |
| `{current_turn}` alone, answered by `chara_info + home_info + venus_data_set` with a level +1 | **absorb a Wisdom** |
| `{event_id, chara_id, choice_number, current_turn}` | event choice. `choice_number` = the response's `select_index` (1 = top option); 0 on single-choice events |
| `{event_id}` alone (plus device fields) | ask for the choice preview of the event on screen; answered by `{choice_reward_array}` |

## Generic career fields (`data.chara_info`, `data.home_info`)

| RunState | Source | Notes |
|---|---|---|
| `turn` | `chara_info.turn` | turn 1 = Junior Early Jan. A command response keeps turn N; the turn advances on the response to the last event of the turn |
| `stats` | `chara_info.speed/stamina/power/guts/wiz` | `wiz` = wit |
| `energy`, `max_energy` | `chara_info.vital`, `max_vital` | energy reaches 104 here (max_vital > 100) |
| `mood` | `chara_info.motivation` | 1–5, 5 = great |
| `skill_pts`, `fans` | `chara_info.skill_point`, `fans` | |
| commands | `home_info.command_info_array[]` | `command_type`, `command_id`, `is_enable`, `training_partner_array`, `tips_event_partner_array`, `params_inc_dec_info_array`, `failure_rate` (percent), `level` |
| gain `target_type` | 1 speed, 2 stamina, 3 power, 4 guts, 5 wit, 30 SP, 10 energy | confirmed |
| bond | `chara_info.evaluation_info_array[]` (`training_partner_id`, `evaluation`) | **confirmed**: partner ids 1–6 = `support_card_array[].position`. 101+ are scenario NPCs (`venus_data_set.evaluation_info_array` maps 101→9001 Tazuna, 102→9002 Akikawa, 103→9003 Etsuko, …) |
| cards | `chara_info.support_card_array[]` (`position`, `support_card_id`, `limit_break_count`, `owner_viewer_id`) | position 6 is the borrowed card: `owner_viewer_id` ≠ 0, so scrub it |
| objectives | `chara_info.route_race_id_array` | ids in master.mdb `single_mode_route_race` (`turn`, `condition_id` = program id). Unchanged through the run |

### Home commands, confirmed

| command_type | command_id | RunState `Command` |
|---|---|---|
| 1 | 101 speed, 105 stamina, 102 power, 103 guts, 106 wit | `kind="train"` |
| 1 | **601 speed, 602 stamina, 603 power, 604 guts, 605 wit** (summer camp; checked on the gains) | `kind="train"` |
| 3 | 301 outing, 390 goddess outing (Progenitors card), 304 summer outing (replaces rest in summer) | `kind="outing"`, ids `outing` / `outing:goddess` 390 is listed (and enabled) from turn 1 but only usable once the Progenitors card's `chara_info.evaluation_info_array` entry (the one whose `group_outing_info_array` holds 9040-9042) has `is_outing: 1`, turns 13-20 in the recorded runs; the parser drops it before that |
| 4 | 401 race (opens the race list) | `kind="race"`, id `race` |
| 7 | 701 rest (disabled in summer) | `kind="rest"` |
| 8 | 801 infirmary (enabled only with a bad condition) | `kind="infirmary"` |

On an objective race turn every command except 401 is disabled (turns 25, 33, 36, 46, 59).
The GM year-end race (turn 24) is **not** forced, and every command stays enabled.

The packet gives no gain preview for rest, outings or races. The parser uses nominal energy values
and the scorer overrides them from `config.yaml` `nominal_energy`. Measured on the capture (decision →
next turn): rest +50 (2/2), summer outing +40, race −15 (once −20), objective race 0, goddess outing
+31/+44/+50. The goddess outing also gave about +0..+71 stats and +0..+35 SP (`nominal_gains`).

`command_info_array[].level` (= `chara_info.training_level_info_array`) is the facility level, parsed into
`Command.level`. There is no progress-point field. Every facility gained a level one or two turns after
each year-end race (turns 26, 50, 74).

## Grand Masters block: `data.venus_data_set`

| Key | Meaning |
|---|---|
| `venus_chara_info_array[]` | `{chara_id, venus_level}` per goddess: the Insight Levels |
| `spirit_info_array[]` | the tree: `{spirit_num, spirit_id, effect_group_id}`, one per filled node, **not sorted** |
| `venus_chara_command_info_array[]` | fragment icon per action: `{command_type, command_id, spirit_id, is_boost}` |
| `venus_spirit_active_effect_info_array[]` | `{chara_id, effect_group_id, begin_turn, end_turn}`; an entry with `begin_turn == turn` means a Wisdom was **absorbed this turn** (401 Red, 411 Blue, 421 Yellow) |
| `command_info_array[]` | the scenario's **extra** gains per training command (see below) |
| `evaluation_info_array[]` | `{target_id, chara_id, member_state}`: NPC partner id → chara id |
| `venus_race_history_array` | `{race_num, turn, result_rank}`: the year-end races (6, 11, 18 on turns 24, 48, 72). They **run by themselves** at the end of those turns: the player trained on 48 and rested on 72 and both races are recorded |
| `venus_race_condition`, `race_*`, `live_item_id` | race bookkeeping, not used |

### Real gain = home gain + scenario gain (confirmed)

`venus_data_set.command_info_array[i].params_inc_dec_info_array` is **added** on top of
`home_info`'s preview, not already included in it. On all 24 trainings in the capture, the actual
stat/SP/energy change was exactly home + venus. For example, turn 22 speed after a Red absorb was
home 35 + venus 13 = 48 actual, and SP 12 + 15 = 27. It carries the tree's flat bonus, the active
Wisdom's one-turn boost, and Red's energy discount (energy +3/+4). The parser sums both.

### Goddess ↔ colour (from master.mdb `text_data` category 6, and energy on absorb)

| chara_id | Goddess | Colour | Evidence |
|---|---|---|---|
| 9040 | Darley Arabian | **Red** | absorbs took energy 60→104 and 72→104 |
| 9041 | Godolphin Barb | **Blue** | absorb left energy unchanged |
| 9042 | Byerley Turk | **Yellow** | absorb left energy unchanged |

Level sequence in the capture (B/R/Y): 1/0/0 at turn 15 → Y 15 → R 22 → R 27 → B 32 → Y 38 →
B 44 → R 49 → R 55 → R 61 → Y 67 = 3/5/3 by turn 67. By turn 32 it is B2/R2/Y1.

### spirit_id → colour and type (confirmed; formula = database for all 18 ids)

`single_mode_venus_spirit_group (spirit_id, chara_id, bonus_group, …)` gives the mapping. It matches
this formula for all 18 ids (1–6, 9–14, 17–22), and `gm/master.py` falls back to it when master.mdb is missing:

```
colour = (spirit_id - 1) // 8      # 0 Red (9040), 1 Blue (9041), 2 Yellow (9042)
type   = (spirit_id - 1) % 8       # 0 speed, 1 stamina, 2 power, 3 guts, 4 wit, 5 SP  (bonus_group = type + 1)
```

### spirit_num → tree position

```
fragments   1 2 | 3 4 | 5 6 | 7 8
crystals     9  |  10 |  11 |  12
merged          13    |     14
wisdom                15            (spirit_id = goddess chara_id 9040/9041/9042, effect_group_id 0)
```

Fragments fill 1–8 in order. A crystal appears as soon as its pair is complete, and so on up the
tree. Node 15 present means `wisdom_ready`. Node 15's `spirit_id` is the actual Wisdom colour
(`RunState.wisdom_color`). Checked on every tree in the captures (10 Wisdoms):

- Crystals and merged crystals take the **left child's colour** (all 60 combined nodes). Their type
  comes from either child; the left child won in most cases.
- Wisdom colour follows the slot 1 / slot 5 rule: guaranteed if they match, otherwise the majority
  of those two colours among the 8 fragments, and a tie is a coin flip. All 10 Wisdoms agree with
  `wisdom_color_from_full` (turn 27: B/R 2–2 tie went Red).

**After an absorb (confirmed):** the absorb response and every response until the turn ends still
list the full, spent tree with node 15. `venus_chara_command_info_array` is `[]` and nothing drops for
the rest of that turn (the action after an absorb never added a fragment). The tree is `[]` from
the next turn. The parser detects the absorb from `venus_spirit_active_effect_info_array[].begin_turn
== turn` and reports an empty tree, `wisdom_ready = False` and `absorbed_this_turn = True`.

### Bonus values (confirmed)

`effect_group_id = 10 × (type + 1) + k`. The bonus is `effect_value_2` of
`single_mode_venus_spirit_effect` (`effect_type 1`, `effect_value_1` = stat target 1–5/30):

| k | node | children | bonus |
|---|---|---|---|
| 1 | fragment | | +1 |
| 2 | crystal (9–12) | same colour | +2 |
| 3 | merged (13–14) | same colour | +2 |
| 4 | crystal (9–12) | mixed colours | +3 |
| 5 | merged (13–14) | mixed colours | +3 |

This held for all 60 combined nodes in the capture (22 / 4 / 17 / 17), so the hard-coded +2 same /
+3 mixed in `gm/mechanics.py` is right. The parser reads it from the packet anyway.

### Fragment icon per action (confirmed)

`venus_chara_command_info_array[i].spirit_id` is the colour and type of the fragment that action
gives. Keys: trainings `(1, 101…106 / 601…605)`; **every outing (301/304/390) shares `(3, 0)`**,
race `(4, 401)`, rest `(7, 701)`. Infirmary has no icon.

**`is_boost == 1` is ×2.** Every boosted action in the capture (27 of them: trainings, races,
outings, rest) added 2 fragments of that `spirit_id`. Every non-boosted action (19) added 1.
Extra fragments on top of the icon come from the Progenitors card: 5 of 12 trainings with it on the
facility gave one more fragment (turns 30, 31, 34, 35 and turn 6 of a second run), and no training without
it ever did (**confirmed**, Milestone 3). The goddess outing gives only its icon's fragments. The list is `[]` when the
tree is full (8) or a Wisdom was absorbed this turn. On an objective race turn it holds only the race icon.

## Supports (`RunState.commands[].supports`)

| Field | Source |
|---|---|
| `card_id` | `support_card_array[position = partner id].support_card_id` |
| `bond` | `evaluation_info_array[training_partner_id].evaluation` |
| `card_type` | master.mdb `support_card_data`: `support_card_type` 1 → by `command_id` (101 speed, 105 stamina, 102 power, 103 guts, 106 wit), 2 → `friend`, 3 → `group` |
| `is_friend` | card_type friend or group |
| `is_friendship` | bond ≥ 80, not friend/group, and card_type = the facility (summer facilities count as their normal type) |
| `has_hint` | partner id in `tips_event_partner_array` |
| `is_ancestors` | the group card whose chara is a goddess: `[Chasing Eternal Glory] Progenitors and Guides` (30137, chara 9040) |

NPC partners (ids 101+, e.g. Etsuko, Akikawa) are left out of `supports`. They are **not** heads for
Blue (**confirmed**, Milestone 3): after a Blue absorb `tips_event_partner_array` lists every support card
on every facility and never an NPC, and the realised SP was +20 for one card + one NPC (turn 44), +40 for
two cards (turn 9, second run). Three cards gave +51 on turn 32 (not 60): **VERIFY** with more absorbs. Without master.mdb, `card_type` is
empty and `is_friendship`/`is_ancestors` are False. The Progenitors card is still visible because its
`evaluation_info_array` entry has `group_outing_info_array` with the three goddesses.

## Objective races

`RunState.objective_race_next_turn` = turn + 1 is the `turn` of one of the run's
`route_race_id_array` entries in `single_mode_route_race` (this run, Special Week: 12, 25, 33, 36, 46,
59, 66, 70, plus the GM final, id 990000, on turn 78). This needs master.mdb. Without it, the flag stays
False. The current turn's race is still flagged `objective` because only 401 is enabled.

## Events (Milestone 5, confirmed)

`gm/events.py` implements this section. Counts are from the two recorded careers (2,919 files).

**The event on screen** is `data.unchecked_event_array[0]` in a full state response (it has
`chara_info` + `home_info`, so it parses like any other state; `RunState.event`):

| Field | Meaning |
|---|---|
| `event_id` | event kind, shared by many stories: 10000/10002/20000 trainee/support events, 3001-3136 trainee story, 21074/21084/21078 Progenitors card, 205xxx Grand Masters scenario |
| `story_id` | the specific event; title in master.mdb `text_data` category 181 (e.g. 830137003 "A Change of Pace with the Goddesses") |
| `chara_id`, `event_contents_info.support_card_id` | who it is about (0 when none) |
| `event_contents_info.choice_array[]` | one entry per option, top first (`gain_select_id_index` 1..n). One entry = nothing to choose (the request then sends `choice_number: 0`) |

Further events of the same turn stay in the array and come back one at a time. 760 choice requests:
467 single-choice, 138 with 2-3 options (the rest answer events listed before the first parsed state).

**Choice preview.** When an event with options is shown, the client often (47 of 138 times) sends
`{event_id}` and gets `data.choice_reward_array` only: `[{select_index, gain_param_array: [{display_id,
effect_value_0, effect_value_1, effect_value_2}]}]`. A `select_index` listed twice has two possible
outcomes (random success/fail). It has no story id: it belongs to the state shown just before it.
Checked on all 47 against the stat change after the pick:

| display_id | Meaning | effect_value_0 / _1 |
|---|---|---|
| 1 / 2 | parameter up / down | 1-5 speed..wit, 10 energy, 11 max energy, 20 mood, 30 SP / amount |
| 4, 5 | bond | support card id (4) or chara id (5) / amount (+5 in every case seen) |
| 6 | skill hint | skill id (`text_data` 47) / hint level |
| 9 | condition gained | condition id (`text_data` 142): 7 Fast Learner, 9 Hot Topic, 10 Practice Perfect, 102 Pure Passion: Progenitors ...; 1-6, 12, 19-21 are bad |
| 37 | condition gained | seen once: 4 Slow Metabolism, next to Speed -5 / Power +5 (**VERIFY**) |
| 24 | goddess shard | 9040 Red / 9041 Blue / 9042 Yellow (the Change of Pace colour pick) |
| 8, 10, 12, 13, 21 | not decoded | 10:1 and 10:2 appear on the first Change of Pace, 13:9 on "From Goddesses to Students"; valued 0 |

**master.mdb has no per-event outcomes.** `single_mode_event_choice_reward (id, disp_type,
effect_value_type_0..2)` and `single_mode_event_cr_priority` only describe how each `display_id`
is drawn and sorted. Outcomes come from the preview, or from `data/events.sqlite` (previews harvested
from captures by `tools/build_event_db.py`, plus hand entries).

The Progenitors card's **"A Change of Pace with the Goddesses"** (story 830137003, event 21074, later
21084) is the Ancestors colour pick: choice 1 Darley Arabian (Red shard, +4 SP), 2 Godolphin Barb
(Blue, +4 Speed), 3 Byerley Turk (Yellow, +4 Stamina), all with +5 Progenitors bond. One preview
(turn 26, first career) also listed Pure Passion (condition 102) on every choice; one (turn 36) had
+4 SP on all three.

## Outside the career turn

Read by `capture/source.py: parse_packet`, which sets the panel's phase from them. Written from the
code on 2026-12-22. Unlike the sections above, these were not re-checked against captures here.

| Response field | Use |
|---|---|
| `friend_support_card_data` + `succession_trained_chara_data` | career setup opened. `succession_trained_chara_array` inside the second holds the rental parents |
| `reserved_race_info.reserved_race_array[]` | saved agendas: `deck_num`, `deck_name`, `race_array[]` of `{year, program_id}` |
| `progress_info` or `idle_single_mode_load_info` with `start_time` and `end_time` (UTC) | independent training is running |
| `end_info` | independent training finished: `chara_info` before skill purchases, all ending rewards already paid. `progress_log_info` lists the hints by source |
| `single_mode_factor_select_common` / `single_mode_factor_lottery_common` → `factor_select_info_array` | the spark rolls on offer |
| same block → `lottery_remain_num`, `lottery_count` | rerolls left, rolls made so far (1 / 1 on the first screen, 0 / 2 after a reroll). `factor_relottery_info_array` was empty in all 36 recorded screens |
| `single_mode_finish_common` | career over. `trained_chara` is the updated veteran list |
| `trained_chara` + `user_info` | account load: the veteran list |
| `chara_info.succession_trained_chara_id_1` / `_2` | the selected parents |
| `event_effected_factor_array[]` on turns 31 and 55 | inspiration result: `position` in the family and `factor_info_array[].factor_id`. Before the result, an event with `succession_event_info` marks it as pending |

**Race replays** (`gm/race_watch.py`). `race_scenario` is base64 gzip: frames of distance, speed and
HP per runner, then finish rank, finish time and spurt start, then events (type 3 = skill). The
runners are in `race_horse_data` or `race_horse_data_array`. Team Trials pairs
`race_start_params_array` with `race_result_array` by index. Room matches have `room_id` in
`race_result`.

## Other master.mdb tables (`%USERPROFILE%\AppData\LocalLow\Cygames\Umamusume\master\master.mdb`)

`gm/master.py` loads these read-only. The path comes from the env var `GM_MASTER_MDB`, then
`master_mdb:` in config.yaml, then this default.

| Table | Use |
|---|---|
| `single_mode_venus_spirit_group` | spirit_id → colour/type |
| `single_mode_venus_spirit_effect` | bonus per effect group (above); 401/411/421 and 4001–4205 are the Wisdom active/passive effects |
| `single_mode_venus_crystal_group (chara_id, venus_level, passive_effect_group_id, active_effect_group_id, active_effect_turn)` | each goddess level's permanent and one-turn effect |
| `single_mode_venus_sprace_data (race_group_id, turn_num)` | special races on turns 24, 48, 72 |
| `single_mode_route_race` | objective race turns (above) |
| `support_card_data` | card type (above) |
| `single_mode_venus_training_plate (value_min, value_max)` | 1–5 / 6–19 / 20+: probably the gain-preview tiers. **VERIFY** (not used) |
| `text_data` | names (category 6 = characters, 75 = support cards, 181 = event titles by story id, 47 = skills, 142 = conditions) |
| `single_mode_event_choice_reward`, `single_mode_event_cr_priority` | how a preview `display_id` is drawn and sorted; no outcomes |

## Still open (VERIFY)

- Blue SP with 3+ heads (turn 32: +51 for three cards).
- Facility level progress per training (no field; `mechanics.FACILITY_LEVEL_POINTS` is a guess).
- `single_mode_venus_training_plate` meaning.

## Privacy

Requests carry `viewer_id`, `device_id`, `device_name`, `ip_address`, `keychain` and similar fields.
Responses carry `data_headers` (`viewer_id`, session `sid`), `support_card_array[].owner_viewer_id`
(the friend you borrowed from), and other players' `viewer_id`/`trainer_name`/`owner_trainer_name`
in race results. `tools/make_fixture.py` strips all of them before anything goes into
`tests/fixtures/`. `captures/` is git-ignored.
