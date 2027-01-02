# Rice Shower Advisor

Read-only helper for the Umamusume Global **Grand Masters** scenario: reads the run
state each turn and ranks what to click, with reasons. It never clicks for you.

Choose **Stable** (default) or **Experimental** in the Advisor bar on the Live page or
desktop overlay. Below 50 energy, both give 25% more weight to energy gained or spent
before turn 77, except on objective races or when absorbing Red. Training bond gains,
including Blue's extra bond, are weighted by the chance of success.
Both now use the previous Experimental recovery, Blue and Wisdom timing rules.
For Blue, the advisor prices the extra skill discounts at 70% of their predicted
value, separates first access from raw rewards, and accounts for Change of Pace
and Pure Passion. It also reranks training after activation ([Blue replay](tools/blue_replay.py)).
Before turn 77, at 50 energy or more, it adds 50% of the usable energy value for rest
and outings, except on objective races or when absorbing Red. On turn 77 it caps the
fifth Goddess outing's completion bonus at 75 points.
In a Red push it also prices energy by what the tree still needs ([plan report](docs/planner_report.md)).

**Experimental** adds [Rae's pacing](docs/promotion_benchmark.md). It aims for four uses per
year, keeps the first two Junior timings flexible and saves Junior Red for the fourth use
when possible. It uses recorded year starts, keeps counting through finals and flags
deadlines that need extra fragments from Guides. Both modes count confirmed activations
above level five. A trailing + means missing history may hide additional activations.
For the original Stable ranking set `stable_wisdom: false`. To replay the prior Experimental
ranking in the Experimental slot set `pacing.rae` to false.

Switching immediately reranks the current turn for all connected panels. The app remembers
the choice across restarts in `runs/config.yaml.advisor`. Reports rescore the whole career
using the advisor selected when the rebuild starts.

Testers and players: start with the [install guide](docs/INSTALL.md). The live panel follows the
game from one screen to the next:

| In the game | In the advisor |
|---|---|
| Between careers | [Spark presets](#spark-presets) |
| Career setup | [Career setup](#career-setup): parents, affinity, skill forecast and agenda |
| Independent training | Countdown, confirmed lineup forecast and optional Windows completion alert |
| Spark selection | Ranks, scarce sparks and next-roll estimates for your preset |
| A normal career turn | [Career decisions](#career-decisions), ranked actions, events, races, skills and [inspirations](#inspirations) |
| Skill learning screen | Skill purchases in front (needs Rice Setup Probe) |
| Race replay | [Race Watch](#race-watch) (follows the game with Rice Setup Probe) |
| Team Trials menu or match finish | [Team Trials](#personal-team-trials) standings or the latest match breakdown |
| Career finished | [End-of-career screen](#milestone-11--testers-end-of-career-feedback-secret-events-releases) and feedback export |

Plan and research: see the "Grand Masters Run Advisor — Research & Implementation Plan" doc.

## Status

| Part | State |
|---|---|
| `gm/mechanics.py` – fragment tree, crystal bonus, Wisdom colour rules | done, tested |
| `gm/evaluate.py` – scorer + absorb advice (config-driven) | **v2 (Milestone 3)**: absorb/hold composites, Wisdom value by turn, end thresholds, races, facilities; checked against a recorded run ([report](docs/scorer_v2_report.md)) |
| `gm/plan.py` – goddess plan milestones | done |
| `gm/pacing.py` – VF calendar anchors, Red anchor trees, slack, required doubles | v2: skips Red anchors the tree can no longer reach, tested |
| `gm/parse.py` – packet → RunState | Milestone 2: full Grand Masters state (tree, crystals, levels, ×2 icons, supports, objectives), golden-tested on real Global packets |
| `gm/master.py` – optional master.mdb loader (spirits, bonuses, cards, objective turns) | Milestone 2; formula fallback without the file |
| `tools/replay.py` – parse a capture folder, one line per turn with the best advice | Milestone 2 |
| `tools/compare.py` – advisor vs the player's actual choice per turn: top-1/top-3 agreement, biggest gaps | Milestone 3 |
| `tools/make_fixture.py` – scrubbed JSON fixture from a captured response | Milestone 2 |
| `tools/dump_keys.py` – explore captured packets | done (schema in [docs/packet_schema.md](docs/packet_schema.md)) |
| `tools/probe.py` – find how the in-game DLL delivers packets (UDP + TCP on 17229/4693, dumps) | ready, tested on fake feeds |
| `capture/carrotblender.py` – CarrotBlender UDP protocol (framing, AES-CBC, chunks) + `--source carrotblender` | working live on Steam Global |
| `tools/relay.py` – capture + forward to UmaLauncher | optional; default port 17229 |
| `capture/source.py` – state sources: JSON replay, dump-folder watcher, HTTP relay | Milestone 1, tested |
| `gm/serialize.py` + `web/` – live browser panel (`py -m gm.serve`) | Milestone 1, tested |
| `gm/targets.py` – per-run target stats: caps, aptitude suggestion, overrides, projection, pace, smooth taper | **Milestone 4**: targets strip + editor in the panel (`POST /api/targets`); checked against the recorded runs ([report](docs/targets_report.md)) |
| `tools/build_pace_curve.py` – stat-by-turn reference curve from captures → `data/pace_curve.json` | Milestone 4 |
| `gm/events.py` – event screens: which option to pick and why (server preview, else `data/events.sqlite`) | **Milestone 5**: ranked options in the Suggested card; advisor = player on 56% of 93 recorded event screens, 87% within 5 points ([report](docs/events_report.md)) |
| `tools/compare_events.py` / `tools/build_event_db.py` – event picks vs the player; known events, odds and outcomes seen (SQLite) | Milestone 5 |
| `gm/racelist.py` – race list ranking, race replay decoding, the continue rule | **Milestone 6**: "If you race" card and a race-result card; advisor = player on 26/29 recorded race entries (28/29 in its top 3) and 17/17 continue decisions |
| `tools/compare_races.py` – race entries and continues vs the player | Milestone 6 |
| `gm/skills.py` – skill shop: prices, end-of-run list, buy-now, evolutions | **Milestone 7**: Skills card; 75% of the player's final buys in the advisor's list, the evolution pick matched on 7/7 careers |
| `tools/compare_skills.py` – skill buys and evolutions vs the player | Milestone 7 |
| `gm/lookahead.py` – a few turns of energy lookahead over the calendar (forced races, summer camp, end of run, a held Red's anchor energy) | **Milestone 8**: `lookahead:` in `config.yaml`, on/off switch; top-1 unchanged at 845/1059, end-of-run and held-Red energy fixed, the Red-push rest not ([report](docs/lookahead_report.md)) |
| `gm/runlog.py` + `gm/report.py` + `tools/report.py` – run log and post-run report: every decision screen per career, advisor vs player, value lost, cross-career tuning rollup | **Milestone 9**: one report per recorded career under `runs/report/` (panel: "last run" → `/report/last.html`); its numbers equal the four compare tools', which now share its capture walkers |
| `gm/rating.py` + final screen – live rating and grade, the T78 final screen (rating centre stage, activity vs rating buy lists, ending-event SP and stats, evolution pick) | **built**: rating badge in the top bar, `+rating` per skill; final screen off by 18 points on average over 19 careers ([plan](docs/rating_plan.md), `tools/compare_rating.py`) |
| `gm/activation.py` + `gm/ttlog.py` – Team Trials: how often each skill fires, and what rating is worth in TT | **built**: the TT skill list and session log ([notes](docs/sp_optimizer_exploration.md), `tools/compare_tt.py`, `tools/tt_stats.py`) |
| `gm/overlay.py` + `gm/desktop.py` + `packaging/` – desktop app, overlay and installer | **Milestone 10** |
| `gm/finish.py` + `gm/update.py` – end-of-career screen, feedback export, update notice | **Milestone 11** |
| `gm/planner.py` – multi-turn plan and Red push | built, tested ([report](docs/planner_report.md)) |
| `gm/wisdom_trial.py` – shared recovery and Wisdom timing | built, tested |
| `gm/sparks.py`, `gm/spark_rating.py`, `gm/spark_catalog.py` – veteran roster, spark presets and roll ranking | built, tested |
| `gm/career.py`, `gm/live_setup.py`, `gm/skill_forecast.py` – career setup planner, live setup and skill forecasts | built, tested; estimates are approximate |
| `gm/chain_value.py` – value of keeping or ending a support card's event chain | built, tested |
| `gm/raceplan.py` – chance of meeting fan and result deadlines | built, tested |
| `gm/inspiration.py` – family spark estimates, distance S outlook and confirmed hits | built, tested |
| `gm/reroll.py` and `web/presets.html` – next-roll estimates and roster rarity | built, tested |
| `gm/race_watch.py`, `gm/race_review.py`, `gm/trial_history.py`, `web/races.html` and `web/trials.html` – Race Watch playback, finish reviews and personal Team Trials | built, tested |
| `gm/connection.py` – checks that the running game loaded CarrotBlender | built, tested |
| `plugins/setup_probe/` – optional Hachimi plugin that reads career setup, the skill screen and the replay clock | experimental ([developer notes](plugins/setup_probe/README.md)) |

## Setup (Windows)

```powershell
cd D:\Documents\WS\umaapp
py -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
py -m unittest
py -m gm.cli examples\turn_classic_june.json
```

`py -m unittest` covers `tests/`. The other checks run separately from the project root:

```powershell
py -m unittest plugins.setup_probe.test_probe   # setup probe installer and viewer
node tests\race_spacing.cjs                     # Race Watch marker layout
node tests\race_review.cjs                      # finish reviews, event jumps, overlay and Team Trials (Playwright and Chrome)
node tests\skill_selection.cjs                  # needs Playwright and Chrome
node tests\career_refresh.cjs                   # needs Playwright and Chrome
```

## Spark presets

The panel opens Presets between careers. The overlay toolbar and Reports page also
link to `/presets` for editing during a run. Use **View career summary** after a
finish to see the last run. When the game sends the career setup list, the panel opens
the parent planner with owned veterans and available rentals. Select the trainee
and parents manually for a preview. The game confirms the lineup only at career
start. Affinity and inheritance chances are estimates. If family data is missing,
refresh the veteran roster or import it again.

Choose an event, style and spark preset during setup. Changes save automatically.
Click **Use for this run** to accept unchanged defaults. The advisor applies the
plan to the next career before turn one and uses the same preset for spark
selection. Event and style links are reusable. **Choose on turn 1** clears the
pending plan. Open the live goal editor to change the active run's preset.

Use **Import veterans** for a JSON array of trained characters, or let the next
account load or career finish supply the roster. The app keeps ranking inputs
and saved presets in `runs/sparks/` beside the active config. The desktop app and
its browser share this folder. Copies saved in the standalone mock stay in that
browser's local storage.

The four Loopa presets use weighted skill targets. CM24, LoH2 and CM26 each have
Pace and End examples linked to their event and style. CM24 uses Long/Turf and
Stamina/Power, LoH2 uses Sprint/Turf and Power/Guts, and CM26 uses Mile/Dirt
and Power/Guts. Save a copy to keep changes. Required
colors must all pass, with any selected spark allowed within a color. For each
grandparent color independently, **Require one** accepts either grandparent and
**Require both** checks each. Below-minimum stars never earn a bonus. Expand a
ranked veteran to inspect each contribution.

**New** means no veteran in the loaded roster has that spark directly. **Rare**
means at most 5% carry it. Counts include all star levels and exclude copies
on grandparents. The app hides the badges until a roster is available.

The server checks the local game database on startup and checks for file changes
every 30 seconds. It also checks the content fingerprint every ten minutes.
**Refresh DB** forces a check immediately. A failed extraction keeps the last
verified catalog, shows a warning, and retries automatically. Set `master_mdb`
in config.yaml or `GM_MASTER_MDB` in the environment for a nonstandard path.

### Sharing presets and comparing spark rolls

**Import presets** accepts one code per line, optionally prefixed by a name and a
colon. Review the decoded names and counts before importing. Duplicate names get
numbered copies. **Export** copies the current configuration or all saved presets.
Use RSP1 for full advisor settings. UMASP1 shares UmaLadder skill priorities
only. The importer resolves game skill IDs to white spark targets and warns about
additional settings it cannot represent. An unknown skill blocks the import.

During Independent Training the live page shows the time remaining and local
finish time. On Windows, expand the overlay and check **Notify me on Windows
when training finishes** to enable a [Windows notification](https://learn.microsoft.com/en-us/windows/win32/shell/notification-area).
Alerts start off. The preference applies to future runs and is shared by the
desktop view and browser tabs. Keep the advisor running. A completed timer
first seen on startup stays quiet, and Windows notification settings can suppress
delivery. The game must send the results before the advisor can compare rolls.
The comparison lists every offered set, including earlier choices on a reroll.
Each rank is the position the new veteran would occupy if added alone to the
eligible roster. Ties share a rank. A failed color requirement shows Excluded.
With a missing parent, ranks are marked as estimates. Without a usable catalog
the app shows the sparks alone. The comparison never submits an in-game choice.

**Next roll estimate** appears only while the game reports a reroll available.
Switch presets to compare the same roll under different priorities. Expand the
line to see which missing must-haves can appear.

| Estimate | Meaning |
|---|---|
| Better rating | The next roll qualifies and beats the best eligible offer. Ties do not improve it. |
| Qualify | When every offer is excluded, the chance of meeting all required colors and star minima. |
| New must-have | At least one direct must-have absent from every offer appears, regardless of color rules. |
| Top 5 | The next roll qualifies and ties or beats fifth place. Shown with at least five eligible veterans. |

The model uses the final build and both family branches. It weights every blue,
pink and green outcome by its star odds, then applies the same filters and
bonuses as the rankings. Skill sparks use the highest learned tier in each
group, with the existing ancestor bonus. Up to seven relevant rollable skills
are enumerated exactly. Larger lists use 16,384 repeatable samples for the
rating estimates. The missing-spark calculation combines the individual
probabilities directly. Missing data or a conflict with the offered sparks
can suppress the forecast without interrupting comparison.

These are community estimates. The [parenting guide](https://uma.guide/guides/parenting-in-umamusume)
describes the stat thresholds and ancestor bonus. The [spark reference](https://uma.guide/guides/sparks)
covers pink stars, high-rank star odds and inspiration rates.

## Career setup

The planner (`/career-setup`, `web/career_setup.html`) opens when the game sends the career
setup list. It works in two ways:

- **With [Rice Setup Probe](docs/RiceSetupProbe.md)**, it follows the trainee, parents, support
  deck, friend card and agenda you pick in the game. **Plan manually** pins another family.
  Agenda edits stay live. **Follow game** resumes.
- **Without it**, pick the trainee and parents yourself.

**Parents.** Rankings cover your veterans and the available rentals, one parent at a time or as
pairs. Each pair shows total affinity, expected must-have hints and the chance of an S in the
run's distance.

**Skill forecast.** For each must-have and nice-to-have skill of the preset, the forecast
estimates the chance of at least one hint from inspirations, events and support cards
(`gm/skill_forecast.py`). Select a skill to see its sources. The event and card rates come from
independent training results in your captures. With little history they lean on fixed priors.

**Deck coverage.** Once the probe sees the trainee and all six supports, including the friend,
and both family lines are known, one warning flags must-haves with no matching support hint,
recorded chain reward, family spark or trainee skill. Select it to see the gaps in **Must-have**.
Other events can still give a hint. The warning clears while the lineup is incomplete or offline.

**Agenda.** The calendar compares the scheduled G1s with each parent's wins and lists the missing
shared ones. A repeated race counts once. Open **Edit Agenda** in the independent training
confirmation for the live agenda, or choose a saved agenda when the game has sent them. When the
editor closes, the last agenda seen stays on screen with its time.

During independent training the same page shows the forecast for the confirmed lineup, including
the skills you prioritized. It needs the start request in the captures folder.

## Career decisions

When the top two actions are less than 15 points apart, **Close call** shows what each
offers. For example, Wit might leave 28 more energy while Guts gives two Red fragments.
Energy accounts for the cap and using Red before training. A ~ marks an estimate. Hover
the comparison for the runner-up and score gap. Both advisors keep their usual rankings.

In Full view, hover an action or focus its shard to preview the **Insight tree**. Outlined
slots are new. The percentages compare the live Wisdom odds with the odds after success.
The preview uses the visible shards, excludes random extra drops, and marks uncertain
crystal types with ?. Click or tap a shard to compare actions in a larger preview, even
when the overlay is folded. Press Escape to return to the live tree.

Open **Career check** beside Skills to review projected stat gaps, distance S for CM
and LoH, remaining inspirations, priority skills and evolutions. After the last inspiration,
a Team Trials note appears if the projected stats and aptitudes also fit that goal.
For a parent preset, the check compares expected target sparks on the parent list with
the most distinct target sparks on one saved veteran before enhancements.

**Evo now** and **Evo T…** call out a time-sensitive condition on this turn or the next.
Open the button for the requirement. Skills shows the full set of alternatives. Checks
use live counters, the race calendar and objectives, named story choices, remaining
training and rest days, and the final shop. An alert can concern just one route to an
evolution. Unknown event timing stays unconfirmed. Projected purchases only count as
learned once the game confirms them.

## Inspirations

In Full view, expand the line under Skills to preview the Classic and Senior
inspirations on turns 31 and 55. Hover over a star count to identify its
source. Each percentage uses that relative's affinity, including shared G1
wins. **Any** combines duplicate copies for a single inspiration. The
[spark reference](https://uma.guide/guides/sparks) gives 1% for a one-star
pink before affinity, while the [parenting guide](https://uma.guide/guides/parenting-in-umamusume)
gives 2%. The advisor uses 1%.

With the target distance at A, the headline estimates the chance of reaching S
over the remaining inspirations. Below A it shows the grade and opportunities
left because the size of an aptitude increase can vary. A pending roll counts
until its result arrives. The panel opens during the event and keeps confirmed
hits separate from upcoming estimates. Hit rates exclude blue stat sparks.
If the family cannot be verified, the panel still shows captured hits.

## Race Watch

**Races** (`/races`) replays captured room matches, career races and Team Trials: field
positions, running order, gaps, speed, HP and skill activations. Playback only affects this page.

- **Course markers** show the end of position keep (Pace Down break), the late race, the last
  spurt and corners C3 and C4. Select a runner to add where their own spurt started. Select a
  marker or an activation to pause there. Corner positions come from `data/race_corners.json`.
- **Follow game** matches the replay to the game's clock through pauses, speed changes and
  seeks. It needs Rice Setup Probe. Playing or seeking by hand turns it off.
- **In the live panel and overlay**, a followed race takes over the view while it plays, then the
  advisor returns. If the replay data hasn't arrived, a line shows the race time and
  "Waiting for replay data".
- **Missed replays.** If the clock matches no captured race, the advisor looks for it among
  horseACT's files from the last 12 hours in `Documents\Saved races`. It only reads them.

### Reviewing a finish

Select **Review finish** in Race Watch or use **Review** on a matching career result.
Skipped races work when the game sends a replay. The full page opens the review at the
finish. During playback the overlay shows current flags beside the runners. Its compact
finish summary leaves with the game clock so the advisor can return.

- Switch runners by gate. The skills count compares distinct activated skills with the
  equipped list. Repeat activations each have their own timestamp. A missing or inconsistent
  loadout leaves the inactive list unavailable. Some passive skills show a fixed condition
  mismatch when the game database and race data establish one.
- **Spurt delay** measures metres from the start of late race, two thirds of the course,
  to the recorded start. The final sixth has a separate course marker.
  [GameTora explains the race phases](https://gametora.com/umamusume/race-mechanics).
  HP at spurt is interpolated from the surrounding samples. The distance alone cannot
  diagnose a stamina shortage.
- Open **Race events** to pause at a skill, spurt, duel, spot struggle, charge, HP depletion,
  block, rush or received debuff. Seeking affects Race Watch only. Block and rush times
  are estimates. Debuffs require a recorded target and a recognized opponent effect.
  [Replay event notes](https://github.com/ayaliz/hakuraku/blob/main/public/notes/events.md)
  explain why some multi-effect skills omit targets.

### Personal Team Trials

Open **Team Trials** (`/trials`) in the advisor or press **TT** on the desktop toolbar.
The live panel switches to the tracker when the game sends the Team Trials menu.
Select **‹ Advisor** to go back at any time. If the game reuses a cached menu without
sending a response, use the toolbar or the page link.

**Last run** opens when the final match score arrives. It shows the match bonus, score,
weekly best, rank and the five races with each runner’s place, skills and points.
Linked runners open their finish review in Race Watch. If the race sheet is missing or
its totals plus the bonus don't match the final score, only the match summary appears.

In **Tracker**, pick a recorded week or **All time**.
The tracker shows your best score, average match score and recorded class cutoffs.
The weekly chart follows each update in order. Open the history below it for exact scores
and timestamps. A positive gap means your weekly best is above that line. **Keep** is
the last safe rank and **Demotion** is the first rank below it. Compare ranks when points
tie. Only published cutoffs appear. They can move after the last recorded update.

Runner rankings highlight the highest and lowest averages in the last recorded lineup
for that period. Sort by average or total points, switch between base points and points
with bonuses, or include earlier builds. Each average uses the runner's recorded starts.
Match scores use the game's final total including team bonuses. A match with a missing
race sheet still counts toward team scores. Opening Team Trials with the advisor connected
updates the standings. Race sheets use the Global Monday 15:00 UTC reset.

**Recent form** compares runners over the latest 30 recorded races per category,
independent of the tracker period. Expand a runner for finish and activation averages, recent scores, the point
breakdown against both teammates and a replay link when that race is still loaded.
The comparison uses points before bonuses. A retrained runner or a change of style
starts a separate entry. Earlier recorded builds remain available for comparison.

**Review** requires at least three races with all three scores, a lower average than
the other two runners and a strictly lower score than both in at least two thirds
of those races. Ties never count as last place. The flag is a prompt to investigate.

Race Watch shows trainer names during playback and leaves out account IDs. The Team Trials
view reads saved local responses on demand and keeps a score summary in memory. It adds
no new history file or upload. Live feeds without saved captures retain results until
the advisor closes.

## Milestone 1 / live panel

A browser panel that re-runs the advisor whenever a new state arrives and pushes it to every
open page (put it on a second monitor). It takes hand-made state JSON or live packets: the
`carrotblender`, `dump` and `relay` sources are parsed by Milestone 2's packet parser.

```powershell
.venv\Scripts\activate
py -m gm.serve --source json examples\turn_classic_june.json   # then open http://127.0.0.1:8765
```

To try the overlay controls in a browser, double-click `Preview-Overlay.cmd` and open
[Overlay preview](http://127.0.0.1:18766/overlay-preview). Keep the console open while previewing.
The launcher uses the sample turn and separate target settings. Drag the toolbar to move the
preview or the lower-right corner to resize it. Hide and Quit affect only the preview frame.
Use **Try a reaction…** to preview race and training outcomes, low energy and each color of
Goddess Wisdom without changing the current turn.
On an already running advisor, visit `/overlay-preview` to see its current turn and settings.

Edit and save the JSON and the page updates within about a second. Other sources:

```powershell
py -m gm.serve --source json examples\                          # follows whichever file you last saved
py -m gm.serve --source carrotblender --save captures             # Steam Global: CarrotBlender UDP on 17229
py -m gm.serve --source dump <CarrotJuicer dump folder>          # new *R.msgpack responses
py -m gm.serve --source relay --save captures --forward http://127.0.0.1:17230   # UmaLauncher moved to 17230
```

Options: `--config <file>` (re-read on every new state, so tuning is live), `--targets <file>`
(another target overrides file), `--port` (default 8765), `--host`, `--forward-udp <port>`
(pass CarrotBlender's datagrams on, e.g. to UmaLauncher), `--relay-port` (default 17229, the Global companion feed). `GET /api/latest` returns the current advice as
JSON; `/ws` is the websocket the page uses (`{"type": "advice" | "status", ...}`).

Example states for checking the panel: `turn_classic_june.json` (mid-tree, x2 shards),
`turn46_red_full.json` (full Red anchor tree two turns before the WBC: "hold RED"),
`turn29_blue_ready.json` (Wisdom-ready Blue tree, 4 heads on Wit), `turn03_junior.json`
(early Junior, rest disabled).

With `--save`, a restart resumes the current career, or the last screen, from packets saved in the
last 12 hours. Packets that aren't a decision point (race replays, event
previews) show as "skip" in the status line at the bottom right.

## Milestone 2 / real packets

`gm/parse.py` turns Grand Masters responses into a full `RunState`; field locations and the
evidence are in [docs/packet_schema.md](docs/packet_schema.md). Card types and objective-race
turns come from the game's `master.mdb`, read-only: set `GM_MASTER_MDB` or `master_mdb:` in
`config.yaml` if it isn't at `%USERPROFILE%\AppData\LocalLow\Cygames\Umamusume\master\master.mdb`.
Without it the parser falls back to formulas (tree, icons and levels are unaffected), and the panel
and the career report warn you and show where the advisor looked.

```powershell
py tools\replay.py captures                  # one line per turn: levels, tree, Wisdom, icons, best action
py tools\replay.py captures --no-master      # same, without master.mdb
py tools\make_fixture.py captures\<ns>R.msgpack tests\fixtures\<name>.json   # scrubbed test fixture
```

## Milestone 3 / scorer v2

On a Wisdom-ready turn the ranking holds composites, "absorb <colour> + <action>" against
"hold + <action>", and the absorb banner is written from the top one. `tools/compare.py`
replays a capture (requests + responses) and scores the advisor against what the player did:

```powershell
py tools\compare.py captures              # per-turn table, agreement, biggest disagreements
py tools\compare.py captures --detail     # every option's breakdown per turn
py tools\compare.py captures --until <ns> --out report.md   # freeze a growing capture, save Markdown
```

Before/after on the recorded career (top-1 48% → 62%, top-3 73% → 88%, absorb-or-hold
40% → 81%) and the evidence behind each rule: [docs/scorer_v2_report.md](docs/scorer_v2_report.md).

## Milestone 4 / target stats

Each run gets five stat targets and an SP budget. They come from this run's override, the
character's default, the aptitude suggestion (best distance aptitude, ties broken by the
objective races' distances) or `config.build`, in that order, and are clamped to the run's
real caps. The scorer's stat value tapers smoothly through each target, and a stat projected
to finish short gets extra weight. The panel shows a targets strip (current, projected,
target, cap, ahead/behind) and an **Edit targets** editor. Saving re-scores at once;
overrides are kept in `runs/targets.json` (git-ignored).

```powershell
py tools\build_pace_curve.py captures --check   # rebuild data/pace_curve.json + projection error
py -m gm.serve --source dump captures            # targets strip + editor
py -m gm.serve --source dump captures --targets my_targets.json   # another overrides file
```

Method, numbers and the burst / race-window fixes: [docs/targets_report.md](docs/targets_report.md).

**Run setup and stat pressure.** At the start of each run the panel asks what the run is for: a
PvP event from `data/pvp_events.json` (Grand Masters-era CM / LoH stat lines from the
umacaratcalculator.com guides) and a variant, or a generic type and distance, plus the running
style. The event's line sets the Stamina requirement and where Power / Wit / Guts drop to their
lower `stat_pressure` band. Team Trials runs use the stat line under `goal: tt:` in
`config.yaml`, with Stamina set by distance. The style and distance decide which hints count, and the type sets the
SP budget. The pick is saved with the run's targets; the chip on the Targets strip reopens it.

**Hints by card.** A card's hint (on a training, or from a Blue absorb) gives one of its hint
skills it can still hint, at 1 + its Hint Lv Up levels, or its stat hint (e.g. Wit +6, SP +5);
a card with no skill left always gives the stats. A skill hint is worth the SP it takes off the
skill's cost (10% per level for 1-3, 5% for 4-5), more for a skill's first hint, scaled by
style / distance relevance. By default, hints that conflict with the run's style, distance,
ground or track score zero (`hints.irrelevant_mult`). Event choices mark these hints
as “off-goal, +0” and still count other rewards such as skill points. Skill restrictions
come from master.mdb. Unknown restrictions leave a hint at full value.

**Trainees.** `data/characters.json` (from GameTora) holds per-trainee tuning, now for Mr. C.B.,
Narita Taishin (Steampunk), Oguri Cap (Christmas) and Daitaku Helios (TT, Front Runner; her secret
event is also valued for unlocking Runaway):
- **Secret events.** A race on a turn a secret event needs won is worth p(win)^(wins left) x the
  reward, with stats and SP x (1 + Race Bonus). Wins are tracked across packets, and objective
  copies of races count.
- **Heals.** Taishin's infirmary gets extra value while Practice Poor is on before the Nikkei Sho.
- **Event choices.** A choice that unlocks a secret event, or steers an event chain, gets extra
  value.
- **Default goal.** The trainee's default goal (CM 23, style, variant) is used until one is picked.

Track-specific hint skills (e.g. Nakayama Racecourse) count only at the event's track.

**Non-race objectives.** Fan-count objectives and result-count objectives (e.g. Christmas Oguri:
top 3 in 2 G1s by Senior Late June) come from master.mdb with the run's route. A race that
counts is worth the drop in the risk of missing the objective, which ends the career
(`races.goal_objectives`). It's small while chances are plenty and large when every chance is
needed. Results count after the objective before it, and year-end races count as fan chances.
Both advisors check the fan minimum before each projected entry. An earlier race can earn
credit for unlocking a later qualifying race. The planner uses one career race per turn and
models a success as earning the first-place fans with the deck's Fan Bonus and a miss as
earning zero. The bonus includes the borrowed support and applies to projected gains only.
When a career payout is missing, `races.fans_per_race` supplies the base before Fan Bonus.

**Goddess dates.** The Progenitors outing is valued as the best of the five dates on offer
(`data/goddess_dates.json`, from GameTora): dates 1-3 with Darley Arabian, Godolphin Barb and
Byerley Turk in any order, then "From Goddesses to Students" (three choices), then "From Students
to You". Each date brings its own energy and mood, and Godolphin's heal and Byerley's max energy
count in full. Only `goddess_dates.reward_share` of the stats, SP, hints and status count, since
the chain is finished either way. The panel names the goddess to pick.

**Victoria Frontier's stream rules.** Blue and Yellow bursts are worth it at 2 heads / 2 new
rainbows; no Blue / Yellow Wisdom is held in Junior (`pacing.junior_holds`); Junior goes Blue,
Red, then Yellow. Stat bands aim Power at 1200 and Wit at 1300, with Guts as the dump stat. On
turns 24-25 Stable checks his restart benchmark (3 bursts + 4 shards). With Ramonu Wit in the
deck and fewer than 5 speed skills learned, a training where she has 4+ heads (or a rainbow on 3+)
lists the speed skills worth buying first: hint 4-5, or corner / straight skills at hint 3, for
the run's style and distance (`ramonu`).

**Charles's benchmark (Twitter).** On turns 48–49 the panel compares current stats with
900 Speed, 600 Power and 600 Wit. Split roughly 1000 between Stamina and Guts if needed
(`pacing.classic_check`). Through turn 48, training earns a bonus for closing gaps against
the recorded growth curve scaled to these targets. The bonus increases toward December,
accounts for failure risk and gives the combined Stamina/Guts target half weight.

With `pacing.classic_races` enabled, the top eligible optional race also earns credit for
closing those gaps. The advisor spreads grade rewards across the five stats, adjusts for
Race Bonus and course aptitude, and discounts the credit for low energy after racing
or a nearby alternative. Entries that improve the chance of meeting a career deadline
keep the full bonus.

From turns 37–48, `pacing.late_wit` lets Wit win close training decisions based on the
next four turns of growth. It protects higher-ranked races and recovery, checks Speed
and Power needs, and limits expected SP costs.

Through turn 48, trainings that would leave Power more than 50 below Guts
(`pacing.max_power_deficit`) rank below safe options. If the gap is already too large
and no training can fix it in one turn, the training that closes the most of it can
still compete with rest, races and outings. This uses the game's preview and stat caps.
From turn 49 the same limit is only a mild pressure: each point the gap past 50 grows or
shrinks costs or earns `pacing.late_power_weight` (0.5). Set it to `null` for the strict limit all run.

## Milestone 5 / events

**Deck chains** shows the current step for each support with a numbered chain, including
the borrowed card. Group outings are tracked separately. The panel marks the event on
screen, finished chains and dropped chains. **Ends chain** in a choice's rewards warns
you before picking. A possible drop with an ambiguous result shows **Check**.
Click an unfinished chain to mark it dropped manually, then click again to undo.
Manual marks are local to the browser and career. A later step clears the mark.
Tracking uses the game's master.mdb and observed events. A missing preview and unknown
rewards can hide a drop. Joining mid-career without earlier captures shows ? for unseen cards.

The event scorer multiplies the drop probability by the change in expected future
deck rewards. It compares keeping the chain with removing it from the pool. Each
remaining non-summer turn through turn 71 has an estimated `events.chain_rate` chance
of advancing one unfinished card, chosen uniformly (252 deck events in 1,200 recorded
turns). This is an approximation. When few opportunities remain, freeing one for a
more valuable card can make ending a chain worthwhile.

`python -m tools.build_chain_rewards captures` rebuilds `data/chain_rewards.json`
from matched in-deck events and their immediate results. Future steps use mean stat,
energy, SP and hint gains valued for the current build. Unseen steps use 15 points
or 30 for a finale. Future choices and further drops are not simulated. Manual marks
in the browser only change the display.

On an event screen with options, the top card turns into **Event**: the option to pick (and its
position, "top" / "bottom"), every option's outcomes and score, and where the numbers come from.
The best source is the server's own preview, which the client fetches when it shows the options.
Otherwise the outcomes come from the known events in `data/events.sqlite`: previews harvested
from earlier captures (135 stories) plus hand rows for the Progenitors events. Values reuse the
scorer: stat targets, SP and energy prices, and the shard's fragment value (so the Ancestors
colour pick follows the plan). Mood, bond, hints and conditions are priced under `events:` in
`config.yaml`.

Some events are shared: each character has their own copy. For a character not seen before, the
advisor uses the other characters' outcomes when at least two copies are known and all agree.

A random option ("Randomly either") weighs its outcomes by their odds when the same database
has any, and the panel shows "odds ~90% / ~10% (GameTora + 3 seen)":

- **published odds**: GameTora's "~NN%", which it gives only for the acupuncturist (all
  characters) and Oguri Cap's Bottomless Pit. They are matched to the preview's outcomes by
  their effects, not their order.
- **outcomes seen**: every random pick in the captures, with the outcome that happened (told
  apart by the stat, energy, mood, SP and condition change after the pick). They move the odds
  from the published ones, or from equal odds when none are published, which count as 10 picks.

```powershell
py tools\compare_events.py captures             # advisor vs player on every event screen
py tools\build_event_db.py captures             # add new previews and outcomes seen to data/events.sqlite
```

Coverage, decoding and the comparison: [docs/events_report.md](docs/events_report.md).

## Milestone 6 / races and continues

The race list opens without a packet, so the races on offer come with the main turn. On a turn
where racing is allowed (and not an objective race), the **If you race** card ranks races
whose fan minimum you meet. If all listed races are locked, the advisor skips racing. Each
race is valued by grade, course fit, secret events and career objectives. All modes plan
for explicit fan deadlines. Team Trials also rewards progress toward the next unique
skill fan threshold while behind the configured pace.
The fan estimate weights first place by course fit times
`races.entry.win_prob` and other places by their frequency among 15 recorded non-wins.
Both payouts include the deck's Fan Bonus and a 1.07 multiplier from the recorded wins.
If finish data is missing, a non-win is estimated at 23.46% of first place. These empirical
adjustments apply only to expected rewards. Career deadlines and entry checks stay conservative.

After a race the client gets the replay, and the panel reads the trainee's finish from it. On a
loss the top card says **Retry** or **Accept** and why:

- retry the Grand Masters final;
- retry a career objective missed on its required place;
- retry a year-end race while more than `races.continues.reserve` continues are left;
- retry a secret event's required win while at least `secret_min` are left;
- otherwise keep the continue.

```powershell
py tools\compare_races.py captures             # race entries and continues vs the player
```

## Milestone 7 / skills

Select **Skills** in any view, including Simple and the folded overlay. **Back to advisor**
returns to the turn. The optional Rice Setup Probe can switch views with the game's skill screen.
The full panel also has a collapsed Skills card and a short buy-now line when a purchase can help.

**Edit plan** searches the entire current shop, including skills outside the suggested lists.
Select **Required** to reserve SP for a skill and its prerequisites, or **Excluded** to skip it
and any upgrades that need it. You can also click a recommendation once to require it and again
to exclude it. Use **Edited only** to find exclusions and switch them back to **Auto**.
**Reset edits** restores all automatic choices.

Edits apply to the goal, rating and parent lists together. The advisor shows changes from Auto
at the same prices and budget, including expected sparks and Team Trials points where applicable.
If required skills cost too much, it shows the shortfall until the plan fits. Confirmed purchases
and new hints update costs. Edits stay local to the current career in `runs/targets.skills.json`
by default. The advisor never buys a skill in the game.

**Targets** follows the run's spark preset. The counter includes learned skills and those available
in the shop. Open it for individual hint levels, remaining inspirations, support cards and known
chain rewards. Select an available target to edit it directly. A small hint badge in Full view
marks a training that could give a missing must-have.
Targets are a checklist. Only **Required** reserves SP.

The shop opens without a packet, so everything comes from the turn's data.

- **On offer:** hinted skills (`skill_tips_array`) and the trainee's own skills (by talent rank).
  A gold needs its white, and ◎ needs ○. A gold or ◎ is shown with its full cost, including any
  lower tier not yet owned ("Killer Tunes + Up-Tempo · 180 SP"). For a negative skill already
  held, **Remove** shows the cost of clearing the penalty and its rating benefit.
- **Price:** base × (1 − hint discount: 10/20/30/35/40% at hint 1–5; Fast Learner another 10%),
  rounded down per skill. This matches every recorded purchase.
- **Value:** tier × effect × fit. Fit covers the run's style, distance and ground. Course,
  season and weather skills count less, and so do position skills that don't suit the style.
  When the run's event has a guide in `data/pvp_skills.json`, the skill's tier there for the
  run's style counts too.
- **Lists:** switch between the goal's list and the rating list, which buys the most rating.
  For a Team Trials goal, the goal's list ranks skills by expected TT points per session: how
  often each skill fires, plus what its rating is worth. The rates come from
  `runs/tt/summary.json` when it exists, otherwise from measured defaults. `skills: tt:` in
  `config.yaml` overrides both.
- **Parent list:** the skills to buy when the trainee will be a parent. Every learned skill can leave
  a white spark: 20% for a white or ○, 25% for a ◎, 40% for a gold, × 1.1 for each parent and
  grandparent that carries it (recorded spark rolls: 173 sparks, 171 predicted). The list buys the
  best expected spark rating under the run's [preset](#spark-presets): must-haves count fully,
  nice-to-haves half, and other skills only use up leftover SP. Without a preset it aims for the
  most white sparks. The final screen shows it as a third block, and each list says how many wanted
  sparks to expect. Blue, pink and unique sparks don't depend on skill purchases.
- **Order:** every list follows the game's own skill order, so rows stay put between updates and
  match the shop; the value column says which matter most.
- **Evolutions:** each needs its base skill (the trainee's own skill at that talent rank) plus
  its conditions; progress comes live from `skill_upgrade_info_array`. The base skill is worth
  the evolution, and the skills an "Obtain at least N … skills" condition still needs share it.
- **Buy now:** only planned skills at hint 4+, in the turns before a scenario race (or velocity
  skills for Ramonu; every tier counts toward her total, ◎ and gold included). Everything else
  waits for the end. Weights are under `skills:` in
  `config.yaml`.

**Skills** near the top brings the purchases to the front, and **Back to advisor** returns. With
Rice Setup Probe this happens by itself when you open and close the game's skill screen, also
in the folded overlay. Totals update once you confirm a purchase, since the game sends nothing
while you select.

```powershell
py tools\compare_skills.py captures            # final buys, mid-run buys and evolutions vs the player
py tools\tt_stats.py captures                  # TT sessions and what rating is worth -> runs\tt\
py tools\build_tt_activation.py captures       # rebuild data/tt_activation.json
py tools\compare_tt.py captures                # predicted vs real TT activations
```

## Milestone 8 / lookahead

Each option on the main turn gets a `lookahead` term: what the energy it leaves is worth over
the next `depth` turns (3 by default). A small rollout tries a main training, Wit or a rest on
each of those turns. It uses the fail rate each would have at that energy (fitted on the
captures) and a typical training's value from this turn's board. The rollout sees:

- the calendar: objective races and the GM race (no choice, no rest), summer camp (trainings
  worth more), and no use for energy after turn 77;
- a Red held for its anchor bringing its +50 on that turn.

In the default `correction` mode the tuned linear energy price stays. The term is the
rollout's value on the real calendar minus the same rollout on an empty one, so ordinary
turns score exactly as before. `mode: full` drops the linear price instead; it agreed less
with the player.

```powershell
py tools\compare.py captures --until <ns>                         # lookahead on (config.yaml)
py tools\compare.py captures --until <ns> --config off.yaml       # with lookahead.enabled: false
```

On 1,059 recorded choices top-1 is 845 either way: 14 top picks change, almost all near-ties.
Fixed: turn 77 (a Wit's +6 energy is worthless on the last training turn). New and arguably
right: don't rest while holding a Red whose +50 lands next turn. Not fixed: resting before a
Red push (`push_flex` can price it, but costs picks elsewhere, so it is off). Holds for Blue /
Yellow boards and infirmary timing are not modelled. It adds about 0.5 ms per state. Details
and sweeps: [docs/lookahead_report.md](docs/lookahead_report.md).

### Next turns

Under the suggested action, **Next turns** shows what the advisor expects to do next: the likely
action for each turn, when that depends on the board, and the energy and shards you should have by
then. While you fill a Red anchor tree it runs up to the anchor and shows the chance that Red is
ready in time. Hover a step to see how often each action was best. It is a forecast, so follow the
suggestion on each new turn.

The boards come from `data/planner_boards.json`, rebuilt with
`py tools\build_planner_boards.py captures`. Settings are under `planner:` in `config.yaml`. How
well the forecast matched recorded runs: [docs/planner_report.md](docs/planner_report.md).

### Confidence cue and Simple view

The suggestion carries a cue based on its lead over the runner-up (`gm/plain.py`):

| cue | lead | strong players took the first pick |
|---|---:|---:|
| Close call | under 15 | about 60% |
| Good pick | 15 to 30 | about 80% |
| Clear pick | 30 or more | about 90% |

The shares come from 1,363 recorded turns and hold on 242 boards rebuilt from Charles's streams.
They say how often strong players agree, not how likely the pick is to be best. `tools/compare.py`
prints the table again; check it after changing the scoring.

**Full / Simple** in the Advisor bar switches the panel's view, and each browser or overlay remembers
its own. Simple shows the turn, energy, mood, one action and one reason in plain words, plus the
second option on a close call and a fail chance of 5% or more. Event choices, Wisdom advice and the
**Skills** button stay. It changes only what is shown: the scores are the same.

## Milestone 9 / run report

After a career, walk the capture folder into a report per career: every decision screen in
order (main turn, event choice, race entry, continue, skill buy, final skill buy, evolution),
with the advisor's pick and runner-up (score and short reasons), what the player picked, and
the value lost: the advisor's top score minus the score of the player's option, in that
scorer's units.

```powershell
py tools\report.py captures                  # every career -> runs\report\ (+ index, last)
py tools\report.py captures --last           # only the most recent career (quicker)
py tools\report.py captures --career 3       # or --run-id 3984
py tools\report.py captures --check          # also print the compare tools' headline numbers
```

- Each screen is marked ✓ followed, ≈ near-tie (under 5 points), ✗ real miss,
  ? unscored (no outcome data, or the player's option is not on the advisor's list) or
  · nothing to choose (objective races, single-option turns).
- The career summary gives agreement per screen type, the total and largest value lost
  (main turns + events + races), the biggest misses with the score components behind each
  gap, and the final skill buy's overlap and value against the advisor's list.
- `results.md` (**Past results** on the Reports page, `gm/results.py`) compares how your finished
  careers ended: rating over time, by trainee, and which measures go with a better rating. Each
  career is compared with your average for the same trainee, and it needs 8 complete careers from
  trainees raised more than once. It shows links, not causes.
- `index.md` lists every career and adds the cross-career rollup for tuning:
  - which score components drive the disagreements (the largest advisor − player
    difference per miss / near-tie);
  - "where the advisor looks questionable": overrides the player repeated in 2+ careers
    (same advisor pick → same player pick) and events where the player never took the
    advisor's pick.
- Careers are split by `run_id`. The walkers in `gm/runlog.py` are the loops of
  `tools/compare*.py`, moved there unchanged: the tools print the same output as before, and
  the report's numbers equal theirs on the same files (`--check`). A full capture
  (~13k files, ~30 careers) takes about two minutes, mostly scoring.
- Each report is written as `.md` and a plain `.html`. The live panel serves them at
  `/report/` and links the most recent career ("last run", bottom right).
- Reports are generated from raw captures: they stay under `runs/` (git-ignored), never
  committed.

## Milestone 10 / desktop app: overlay on the game

Rice Shower Advisor installs as a Windows app that draws the panel as an overlay on top of the game,
like the UmaLadder Companion's overlay. No terminal, no Python needed.

**Install:** download `GM-Advisor-Setup.exe` from the
[releases page](https://github.com/Kratso/RiceShowerFanclubCareerAdvisor/releases) (or build it,
below) and run it. It installs for your user only (no admin), adds
Start menu and desktop shortcuts and an entry in Settings > Apps (uninstall there). Running a
newer setup updates in place. The app starts right after setup. Step by step for testers,
with what the game folder should look like (CarrotBlender alone, or with horseACT):
[docs/INSTALL.md](docs/INSTALL.md).

**CarrotBlender step** (`gm/gamesetup.py`): after installing, the setup finds the game through
Steam (app 3224770, every library) and, when Hachimi Edge is there, offers to set up
CarrotBlender: it copies the bundled `CarrotBlender.dll` (pinned version and SHA-256, fetched
and checked by `build.ps1`) unless one is already there, and adds it to `load_libraries` in
`hachimi\config.json`, keeping every other plugin, after a backup
(`config.json.gm-advisor.bak`). It never installs Hachimi itself, and asks first. The game must
be closed. The Start menu's **Rice Shower Advisor - set up CarrotBlender** (`"Rice Shower Advisor.exe"
--setup-game`) runs both plugin prompts later.

**Live setup** uses the optional [Rice Setup Probe](docs/RiceSetupProbe.md).
The installer asks separately, including when CarrotBlender is already installed.
Manual installation uses the standalone `RiceSetupProbe.dll` release asset.

**Using it:**

- After setup and at Windows sign-in, the advisor waits in the system tray for Umamusume.
  Right-click its tray icon and uncheck **Start with Windows** to opt out. Updates keep
  your choice. Click the icon to open the advisor early. Closing the game returns the
  advisor to the tray. Choose **Quit** to stop it for this session.
- It starts the panel's server inside the app (the CarrotBlender feed on UDP 17229, packets
  saved to the captures folder) and shows it in a frameless, always-on-top, see-through window
  pinned to the game window (`UmamusumePrettyDerby.exe`). The first time it sits at the game's
  top-left corner.
- Drag the toolbar to move it and the corner grip to resize it. Its place is kept relative to
  the game, so it follows the game window. It shows while the game or the overlay is the
  active window, and hides when the game is minimised or another program is in front.
- Toolbar: opacity slider (30-100 %), **Fold / Unfold** (folded = the top bar with turn, energy,
  mood, SP and goddess cards, plus the suggestion or event pick, with the window sized to it), **Races**, **Presets** and **Reports** (each opens in your browser),
  **–** and **×** both hide the advisor in the system tray. To exit, right-click the tray icon and choose **Quit**.
- Click **the portrait beside the opacity slider** to choose a chibi. Use the arrow keys
  to browse the portraits and Enter to select one. In short windows, scroll the portraits
  to see the rest of the roster. Picking a portrait shows that chibi.
  - Rice Shower, Oguri Cap, Inari One, Copano Rickey, Narita Taishin, Mayano Top Gun
  - Curren-chan, Smart Falcon, Mejiro McQueen, Stay Gold, Gold Ship, Orfevre
  - Dream Journey, Fenomeno, Nakayama Festa, Winning Ticket, Biwa Hayahide, Agnes Tachyon
  - Mejiro Palmer, K.S. Miracle, Daiichi Ruby, Daitaku Helios, Haru Urara, Neo Universe
  - Gentildonna

  Turn off **Show chibi** to hide her without losing your selection. The overlay remembers
  both settings. While unfolded, your chibi runs, skips and jumps between visible sections, pausing for about
  9–14 seconds at each stop. She raises a trophy for a win, wipes a tear after a loss and
  reacts to successful and failed training. Activating a Goddess Wisdom summons a crystal
  in that Goddess’s color. She looks worried below 30% energy and fades near the pointer and while you scroll.
  With reduced motion enabled, she stays in the upper corner.
- **Ctrl+Shift+G** hides and shows the overlay from anywhere (`hotkey` in overlay.json, e.g.
  `"Alt+F9"`). Starting the app again while it runs shows the running overlay.
- Your files live in `%LOCALAPPDATA%\GM Advisor`: `config.yaml`, `data\events.sqlite`,
  `captures\`, `runs\` (targets, reports), `overlay.json` and `gm-advisor.log`. Updates and
  uninstalls keep them. The shipped `data\*.json` are refreshed there on every start.
  `config.yaml` follows the shipped one after an update: replaced if you never edited it,
  otherwise merged, keeping the values you changed (previous file: `config.yaml.bak`).
  `config.shipped.yaml` records the version it came from; installs from before 0.11.3 get
  the new file, with the old one kept as `config.yaml.before-update` (`gm/configupdate.py`).
  `events.sqlite` is copied when missing; after an
  update, the shipped odds and secret events replace yours, new known events are added, and the
  outcomes you have seen are kept (`gm.eventdb.merge_shipped`).
- The panel checks that the running game loaded CarrotBlender and says what to fix if it didn't
  (`gm/connection.py`).
- If a Rice Shower Advisor panel already runs on port 8765 (for example `py -m gm.serve` started from a
  terminal), the overlay shows that panel instead of starting its own. If another program
  holds UDP 17229 but no panel answers, the app says so instead of starting.
- Uninstall: Settings > Apps > Rice Shower Advisor (runs `"Rice Shower Advisor.exe" --uninstall`).

**Build** (from a checkout, writes `build\`, which is git-ignored):

```powershell
powershell -ExecutionPolicy Bypass -File packaging\build.ps1     # app + installer
py -m gm.desktop                                                 # the overlay from a checkout (uses the repo's files)
py -m gm.desktop --tray                                          # wait for the game without registering for sign-in
```

`packaging\build.ps1` runs PyInstaller twice: the app (`packaging\gm_advisor.spec`, one
folder) and the setup (`packaging\setup.spec`, one file that carries the app as a zip;
`packaging\setup_main.py` and `gm/install.py`). Build packages are listed in
`packaging\requirements-app.txt`. Setup errors go to `%LOCALAPPDATA%\GM Advisor\setup-error.log`.
Inside the app, Reports > Rebuild runs the tools through the exe itself
(`"Rice Shower Advisor.exe" --tool report.py ...`). `gm/paths.py` splits the files into `APP`
(program files) and `ROOT` (working files, `GM_HOME`). The icon is `packaging\gm_advisor.ico`.
The install and data folders keep the app's old name, GM Advisor, so updates find existing files.

The panel also reads well in narrow windows (below 760 px wide), whether in the overlay or in
a browser beside a portrait game window:

- Live: the top bar packs turn, energy, mood and SP into two rows with the goddess cards
  wrapping below, so the Suggested / Event card shows without scrolling. The ranked actions
  turn into one block per action (name, shard, fail, score on the first line; breakdown bar,
  gains and reasons under it) and move above the insight tree.
- Reports: the career list becomes a dropdown above the report, and wide report tables
  scroll on their own instead of the whole page (`gm/report.py`; the Reports tab adds the
  same rule to reports written before this).
- Above 760 px nothing changes.

## Milestone 11 / testers: end of career, feedback, secret events, releases

**End-of-career screen.** When a career ends (the game's `single_mode_finish_common`
response), the panel shows the trainee's grade, final stats against their caps, sparks, races
and skills, which race-win secret events were earned or missed (and at which race), and the
advisor's agreement with your picks plus the biggest gaps (`gm/finish.py`). Nothing about the
player account is kept. The next career's first turn brings the live panel back; **Back to
live** does it at once.

**Feedback log.** As the career ends, the app rebuilds its report and writes a decision log,
`runs\feedback\career-NN-<run>.json`: every screen with the advisor's pick, the runner-up,
your pick, the value lost, the score drivers, and the energy, mood and fail chances at that moment, misses first (`gm.report.career_json`,
`tools\report.py --json DIR`). **Export feedback** on the end screen (or `/feedback.zip`)
zips every decision log, the readable reports and `config.yaml` to send back. It appears once the
finished career has both its report and its decision log. At startup and between careers,
the app checks saved captures for missing or damaged Markdown, HTML and decision logs.
It skips the active career and healthy reports. **Rebuild reports** still refreshes every
career manually. Repairs need the original captures, which are never included in feedback.

**Automatic reports (tester builds).** With `TESTER_BUILD` on in `gm/version.py` and a
`REPORT_URL` set, the installed app sends each finished career's decision log and report to the
developer (`gm/reporting.py`, received by [receiver/](receiver/README.md)). Careers from before
this version that were never sent go out too, newest first. At most one goes per minute,
10 a day and 200 per install. Nothing is sent until the end screen or the Reports page has shown
the notice, and both have a switch to turn it off. `config.yaml` and captures are never sent, and
Windows user names in paths are masked. A checkout never sends (`GM_REPORT_URL` overrides that
for testing).

**Secret events for every trainee.** `tools\build_secret_events.py` reads GameTora's
training-event data once and stores every character's secret events (Japanese-server
characters included, so upcoming trainees are covered) in the `secret_events` table of
`data/events.sqlite`: 137 events for 109 characters, 91 with race or event-choice conditions
the advisor can value. The rest are shown, not scored. Hand entries in `data/characters.json`
win by name.

```powershell
py tools\build_secret_events.py                 # fetch once and rebuild the table
```

**Version and releases.** `gm/version.py` holds the version. The installer is published on
the [releases page](https://github.com/Kratso/RiceShowerFanclubCareerAdvisor/releases) as
`GM-Advisor-Setup.exe`, tagged `v<version>`. Each release also carries the latest CarrotBlender
release at the time (`CarrotBlender.dll`, unchanged from
[qwcan/CarrotBlender](https://github.com/qwcan/CarrotBlender/releases), MIT, with its license
as `CarrotBlender-LICENSE.txt`). Publish all five assets staged in `build/release-<version>`,
including `RiceSetupProbe.dll` and `RiceSetupProbe.md`. A full build requires Visual Studio
C++ x64 build tools and runs the native probe tests before packaging.

**Update notice.** On start and every 6 hours the app asks GitHub for the latest release
(`gm/update.py`, one unauthenticated request). When it is newer, a banner names the version
with **What's new** (the release page) and **Later** (hides it until the next version). In
the installed app, **Update now** downloads `GM-Advisor-Setup.exe`, checks it against the
SHA-256 GitHub publishes for the upload, and runs it: the setup closes the app, installs the
update and starts it again, keeping your files. It is offered only between careers (no run
going, or on the end-of-career screen). Mid-career the button waits for the career to end.
From a checkout there is no button, only the link. `updates: {check: false}` in config.yaml
turns the check off (existing installs keep their config.yaml, so the key may be missing
there: missing = on).

**Scoring updates (0.11.3)**, each checked against the recorded runs (`tools\compare.py`):

- *Hints.* With several hint icons on a training only one hint fires, at random: a click is
  worth the average of those cards' hints, not the sum. A Blue pop hints every card, so it adds
  the hints the click wouldn't have given.
- *Absorb turn.* After a Wisdom absorb nothing drops until the next turn: shards from the
  training or a goddess event that turn are worth nothing.
- *Race rewards.* A race is valued by the stats and SP a won race of its grade brings with the
  event right after it (G1 ≈ 16 stats / 56 SP at Race Bonus 25%, scaled by the deck's;
  `races.rewards`), and the race list ranks races the same way. Forced races still ahead
  (objectives, year-end races with their year-end events: ≈ 115-210 stats and 180-265 SP)
  count as sure gains, so a stat they will push to its target or cap counts for less now.
- *Bond.* A card's bond point is worth how much sooner it brings the card's rainbow (80):
  about one training with it every 4 turns at +7, each turn of rainbow before the end worth
  `bond.rainbow_turn_value`. Hints add +5 to the card whose hint fires, a Blue pop +5 to every
  card. Progenitors and other friend / group cards keep the flat value.
- *Junior.* 1/1/1 isn't chased: no Yellow 1 by turn 24 in the plan, and the turn-24 year-end
  gate is worth 10 instead of 40. 2/1/0 B/R/Y with 6-8 shards beats 1/1/1 at the end of Junior.

## Phase 0 checklist (done)

Full install steps for the Steam Global client: [docs/SETUP-WINDOWS.md](docs/SETUP-WINDOWS.md).

1. Install Hachimi Edge + CarrotBlender (UDP to 127.0.0.1:17229, decoded by
   `capture/carrotblender.py`) or Trackside. UmaLauncher isn't required.
2. Close UmaLauncher, start the game, then run `py tools\probe.py --game-dir "<game folder>"`,
   play a training turn and press Ctrl+C. Its summary says whether the feed POSTs (use the relay
   source), pushes or dumps files. Send `summary.txt` + `log.txt` from `captures\probe-*`.
3. Play a few turns of a GM run, ideally including: a turn with an x2 icon, a crystal forming,
   a full tree, absorbing a Wisdom, and a race.
4. Run, and keep the output:
   ```
   py tools\dump_keys.py <capture_dir>
   py tools\dump_keys.py <capture_dir> --grep "spirit|venus|goddess|command_info"
   py tools\dump_keys.py <capture_dir> --diff 2
   py tools\dump_keys.py <capture_dir> --json tests\fixtures\turn_001.json
   ```
5. Copy a handful of `*R.msgpack` files into `tests/fixtures/` so the parser can be written and
   tested against real data.

## Tuning

Everything subjective is in `config.yaml`: build presets and the `targets:` section (taper, projection, pace), stat weights, energy price, fragment
and Wisdom values, the goddess plan (default 4 Blue / 5 Red / 3 Yellow, sum 12), absorb rules.
`python -m gm.cli <state.json>` prints a full score breakdown per action so you can see which
term is driving each recommendation.

## Notes

- Turn calendar assumes turn 1 = Junior Early Jan, summer camp 37–40 and 61–64, year-end races
  24/48/72, five finals training turns 73–77 and the GM race on its own turn 78. Verify against
  the packet `turn` field.
- Strategy sources: GameTora mechanics plus the NexusPace / Victoria Frontier transcripts
  (plan doc section 3.3). Red anchors: set slot 1 Red in Early Oct (43/67), pop on Late Dec
  (48/72) and on the GM race turn (78, set on 73).
- State JSON extras the scorer uses: `card_type` and `is_ancestors` per support, `objective`
  per race, `level` per training (facility level), `objective_race_next_turn`, `bursts_done`,
  `sp_bonus_on_board`, `wisdom_color`.
- Scorer v2 notes (details and evidence in the report):
  - Absorb value = Wisdom level value (training bonus × remaining turns, the goddess's own
    effect, end thresholds; 0 at level 5) + the colour's one-turn effect on the chosen action.
    Blue: 20 SP per support card (25 Wit), NPC partners don't count. Yellow: a share of the
    facility's gains per new rainbow. Red: +50 energy, max mood, +35% race on 48/72/78 (the
    year-end races run by themselves at the end of 24/48/72, so any action gets it).
  - Hold value = the same level value a turn later + what waiting can gain (Red only for an
    anchor within `red_hold_max`; Blue/Yellow about the VF threshold) − the next turn's lost
    fragments, scaled by the next tree's slack (free once no later tree can fill).
  - Fragment colour value = ΔP(colour) × that colour's Wisdom value, plus a small plan premium.
  - Mood: each step is worth ~10% of a training's stat gains for the next few turns
    (`mood:` in `config.yaml`), so outings below Great, mood events, Red's max mood and the
    mood a failed training costs are all priced from this turn's trainings.
  - Rest/outing/race energy and the goddess outing's expected gains come from `config.yaml`
    (`nominal_energy`, `nominal_gains`): the packet has no preview for them.
- Using mods / packet capture may breach the game's terms of service. This tool is read-only.
