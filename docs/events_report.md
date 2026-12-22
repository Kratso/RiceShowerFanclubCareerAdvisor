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

## Coverage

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

## Open

- `display_id` 8, 10, 12, 13, 21 are not decoded and count 0. 37 looks like a condition (seen once).
- The client doesn't ask for a preview every time (47 of 138). Whether it depends on a game setting
  is unknown.
- Bond targets use card id (display 4) or chara id (display 5). "Bond already 80+" is detected only
  for cards on a facility this turn.
