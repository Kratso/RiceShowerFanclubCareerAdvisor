# Milestone 5: event advice

Written 2026-12-02. On an event screen with two or more options, the panel's top card now says
which option to pick ("Choice 3 (bottom option)"), lists every option with its outcomes and score,
and says where the numbers came from. Field details: [packet_schema.md, "Events"](packet_schema.md).

> **Since this report:** the table described here as `data/events.json` is now the `events.sqlite`
> database in `data/`, rebuilt with `py tools\build_event_db.py captures`. It also holds outcome
> odds and secret events. Deck chains are valued too. The numbers below are from the original
> table. Current behaviour: [README, "Milestone 5"](../README.md#milestone-5--events).

## How it works

1. **The event.** `gm/parse.py` reads `unchecked_event_array[0]` into `RunState.event` (event id,
   story id, number of options, support card). Titles come from master.mdb `text_data` 181.
2. **The outcomes**, best source first:
   - **Server preview.** When an event with options is shown, the client often asks the server for
     `choice_reward_array`: exact per-option stats, SP, energy, mood, bond, skill hints, conditions and
     goddess shards for this run. It arrives as its own response with no state, so
     `gm.events.EventTracker` (used by every packet source in `capture/source.py`) re-emits the state on
     screen with these outcomes. The panel updates a moment after the event appears.
   - **`data/events.json`**: 30 events harvested from the recorded previews by
     `tools/build_event_table.py`, plus a hand entry for "A Change of Pace with the Goddesses".
   - Otherwise the options are listed with "no outcome data" and no pick.

   master.mdb has no per-event outcome table: `single_mode_event_choice_reward` and
   `single_mode_event_cr_priority` only say how each preview line is drawn. That is why the
   fallback is a table built from previews.
3. **Scoring** (`gm/events.py`), in the scorer's units:
   - stats: `gm.targets.stat_value` (target taper, half value past 1200)
   - SP: `sp_weight`
   - energy: `energy_price`, only for what fits under max energy
   - mood, max energy, bond, hints and conditions: `events:` in `config.yaml`
   - goddess shards: the fragment value of that colour on the next slot (`evaluate.fragment_value`,
     averaged over the six types), so it follows the plan target, the slot 1/5 anchors and the
     Wisdom odds, and is 0 on a full tree.

   An option with two possible outcomes is scored as their average.
4. **The Ancestors pick.** "A Change of Pace with the Goddesses" is scored like any other event,
   through the shard value. The "If Ancestors' event fires: pick …" line on training screens now
   uses the same shard values, so the two can't disagree. It keeps the old slot rule as the
   explanation when the rule agrees. While an event is on screen, the event card replaces that line.

## Character rewards without a live preview

The New Year's Resolutions stories use the same second and third choices (+20 energy
and +20 SP). The first grants +25 [Guts for Bamboo Memory](https://gamewith.jp/uma-musume/article/show/358448)
or +25 Wit for [Matikanefukukitaru](https://gamewith.jp/uma-musume/article/show/302264)
and [Sakura Chiyono O](https://gamewith.jp/uma-musume/article/show/316105).

[Sakura Chiyono O's Dosukoi! Study through Sumo!](https://gametora.com/ja/umamusume/characters/106901-sakura-chiyono-o)
offers Speed +10 and Guts +5 or one hint level for Pace Chaser Savvy ○. The normal
skill relevance rules apply to that hint.

[Nakayama Festa's Eat 'Em and Weep](https://gametora.com/umamusume/supports/30108-nakayama-festa)
gives +10 bond either way. The panel defaults to the first option for its
[higher follow-up success chance](https://umamusumelabo.com/chara_support/ssr-nakayamafesta-kasikosa).
The second offers a larger payout. The immediate scores stay equal because the exact odds
of the later event are unknown.

[Bamboo Memory's Red-Hot Ramen Rumble!](https://gametora.com/umamusume/characters/105301-bamboo-memory)
uses a 10% prior for Slow Metabolism on the larger meal. Recorded observations can update it.
[Matikanefukukitaru's Lucky Card](https://gametora.com/umamusume/characters/105601-matikanefukukitaru)
offers the same random draw in every position. The panel recommends any card. The displayed
score averages the three outcomes equally because their probabilities are unknown.

The current advisor uses `data/events.sqlite` and shared outcomes for matching trainee events.

Display 13 grants the amount in `effect_value_0` to each of the five stats. Each gain uses
its own stat target and cap. The summary groups them as “All stats”. In the captured
Mystery Fortune Ritual! preview, option one grants all stats +7 and bond +7 on success,
or Wit +4 and an end to the chain on failure. Option two grants energy +5 and bond +5
and ends the chain. These outcomes are available even on a fresh install.

The advisor also handles [Palmer's Resolutions](https://gamewith.jp/uma-musume/article/show/344483)
and [Those Who Ran Before](https://uma.guide/guides/grand-masters) without a preview.
For the latter, live reward indices map to the three visible choices. Without a preview,
each goddess's level determines the rewards and the level sum determines the gold hint level.
Reports map the request's `choice_number` through the same screen's `gain_select_id_index`
list. For example, ID 5 means button 2 on [1, 5, 4] and button 3 on [1, 3, 5].
An unavailable or unmatched mapping leaves the player choice unscored.

## Coverage at the original milestone

| | events |
|---|---|
| With outcome data in `data/events.json` | 30 stories: support card events of the recorded decks, trainee events of the two recorded trainees, both Progenitors events ("A Change of Pace with the Goddesses" hand-checked, "From Goddesses to Students") |
| Any event, when the client asks for a preview | exact outcomes live |
| Not covered without a preview | the Grand Masters scenario's own choice event "Those Who Ran Before" (205023, 3 options, never previewed), the trainee story events (New Year's Resolutions / Shrine Visit, Summer Camp Year 2, Extra Training, Victory!, Get Well Soon! …), and support events never previewed |

Every other Grand Masters scenario event in the captures (205xxx) has a single option, so there is
nothing to choose. To grow the table, play with `--save captures` and re-run
`py tools\build_event_table.py captures`.

## Against the player (`py tools\compare_events.py captures`)

138 event screens with 2+ options in the two recorded careers:

| | screens | advisor = player |
|---|---:|---:|
| outcome data from the server preview | 47 | 31 (66%) |
| from `data/events.json` | 46 | 21 (46%) |
| no data | 45 | – |
| **all with data** | **93** | **52 (56%)** |
| "always the top option" baseline | 93 | 64 (69%) |
| advisor = player, or within 5 points of the player's option | 93 | 81 (87%) |

Of the 41 disagreements, 29 are near ties (under 5 points). Most are a Change of Pace on a full tree,
where the shard is lost and only +4 Speed / Stamina / SP differ, and the player took the top option.
The 12 real disagreements:

- **Change of Pace, 5 times, Red over the plan colour.** On turns 15/22/32/34/47 the player took
  Darley Arabian (Red) while the plan target was Blue or Yellow, at 11-22 points. The player
  seems to build more Red than the default plan (4 Blue / 5 Red / 3 Yellow). If that is the
  intent, change `goddess_plan` / `colour_preference` in `config.yaml`: the event follows the
  plan, so fixing the plan fixes the event pick.
- **Energy over stats, 5 times.** "What I Can Try" (+17 energy +17 SP over +8/+8/+8 and a hint),
  "The Joy of Being Together", "Sundown Showdown", "Embracing Guidance". Energy was 43-85. The scorer
  prices energy at 0.35 a point, as it does for training. The player values it more, or just took
  the top option (4 of the 5 were choice 1).
- **"Must-Win Match", twice: the advisor took Stamina +20, the player Wit +20** (5 points apart).
  Equal-size gains, so the stat targets decide it.

The "always top" baseline wins on raw agreement because the player picks the top option 69% of the
time, including on near ties. The advisor's value is in the cases it explains: energy wasted at 100,
the Slow Metabolism risk on "A Rush of Good Karma", the Pure Passion and Practice Perfect conditions,
and which goddess shard helps the Wisdom odds.

Caveat: the table was harvested from the same captures, but it holds outcomes only, never picks.

## Reward decoding and replay

The installed game's `text_data` category 394 defines the reward descriptions.
Displays 19 and 20 apply to the stat just trained. The tracker remembers the
facility across consecutive events on the same turn, including an answered
choice followed by Extra Training. With no command result, the score uses the
average across the five stats and labels the uncertainty. Displays 14 and 34
apply a gain or loss to a random subset. Each stat contributes its weighted
value times the chance of inclusion.

Health rewards use the conditions currently present. A cure of one random bad
condition receives the mean healing value. Direct skills use the estimated
skill points saved after hint discounts and goal relevance. Race grade and
finish rewards, random skill chances and delayed hints have no fixed amount
in the preview. The advisor names them and gives no extra choice credit.

Replaying the three full careers from this batch scored all 147 event screens
without an unknown reward. The export check excluded all three evolution-only
captures. A finished report needs a recorded main decision before turn 78.

## Open

- The client doesn't ask for a preview every time (47 of 138). Whether it depends on a game setting
  is unknown.
- Bond targets use card id (display 4) or chara id (display 5). "Bond already 80+" is detected only
  for cards on a facility this turn.
