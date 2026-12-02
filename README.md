# gm-advisor

Read-only helper for the Umamusume Global **Grand Masters** scenario: reads the run
state each turn and ranks what to click, with reasons. It never clicks for you.

Plan and research: see the "Grand Masters Run Advisor — Research & Implementation Plan" doc.

## Status

| Part | State |
|---|---|
| `gm/mechanics.py` – fragment tree, crystal bonus, Wisdom colour rules | done, tested |
| `gm/evaluate.py` – scorer + absorb advice (config-driven) | v1, tested on a hand-made turn |
| `gm/plan.py` – goddess plan milestones | done |
| `gm/pacing.py` – VF calendar anchors, Red anchor trees, slack, required doubles | v1, tested |
| `gm/parse.py` – packet → RunState | Milestone 2: full Grand Masters state (tree, crystals, levels, ×2 icons, supports, objectives), golden-tested on real Global packets |
| `gm/master.py` – optional master.mdb loader (spirits, bonuses, cards, objective turns) | Milestone 2; formula fallback without the file |
| `tools/replay.py` – parse a capture folder, one line per turn with the best advice | Milestone 2 |
| `tools/make_fixture.py` – scrubbed JSON fixture from a captured response | Milestone 2 |
| `tools/dump_keys.py` – explore captured packets | done (schema in [docs/packet_schema.md](docs/packet_schema.md)) |
| `tools/probe.py` – find how the in-game DLL delivers packets (UDP + TCP on 17229/4693, dumps) | ready, tested on fake feeds |
| `capture/carrotblender.py` – CarrotBlender UDP protocol (framing, AES-CBC, chunks) + `--source carrotblender` | working live on Steam Global |
| `tools/relay.py` – capture + forward to UmaLauncher | optional; default port 17229 |
| `capture/source.py` – state sources: JSON replay, dump-folder watcher, HTTP relay | Milestone 1, tested |
| `gm/serialize.py` + `web/` – live browser panel (`py -m gm.serve`) | Milestone 1, tested |
| Scorer v2 (M3), tree simulator (M4), run log/report (M5), in-game overlay (M6) | later milestones |

## Setup (Windows)

```powershell
cd D:\Documents\WS\umaapp
py -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
py -m unittest
py -m gm.cli examples\turn_classic_june.json
```

## Milestone 1 / live panel

A browser panel that re-runs the advisor whenever a new state arrives and pushes it to every
open page (put it on a second monitor). It takes hand-made state JSON or live packets: the
`carrotblender`, `dump` and `relay` sources are parsed by Milestone 2's packet parser.

```powershell
.venv\Scripts\activate
py -m gm.serve --source json examples\turn_classic_june.json   # then open http://127.0.0.1:8765
```

Edit and save the JSON and the page updates within about a second. Other sources:

```powershell
py -m gm.serve --source json examples\                          # follows whichever file you last saved
py -m gm.serve --source carrotblender --save captures             # Steam Global: CarrotBlender UDP on 17229
py -m gm.serve --source dump <CarrotJuicer dump folder>          # new *R.msgpack responses
py -m gm.serve --source relay --save captures --forward http://127.0.0.1:17230   # UmaLauncher moved to 17230
```

Options: `--config <file>` (re-read on every new state, so tuning is live), `--port` (default
8765), `--host`, `--relay-port` (default 17229, the Global companion feed). `GET /api/latest` returns the current advice as
JSON; `/ws` is the websocket the page uses (`{"type": "advice" | "status", ...}`).

Example states for checking the panel: `turn_classic_june.json` (mid-tree, x2 shards),
`turn46_red_full.json` (full Red anchor tree two turns before the WBC: "hold RED"),
`turn29_blue_ready.json` (Wisdom-ready Blue tree, 4 heads on Wit), `turn03_junior.json`
(early Junior, rest disabled). Packets that aren't a decision point (race replays, event
previews) show as "skip" in the status line at the bottom right.

## Milestone 2 / real packets

`gm/parse.py` turns Grand Masters responses into a full `RunState`; field locations and the
evidence are in [docs/packet_schema.md](docs/packet_schema.md). Card types and objective-race
turns come from the game's `master.mdb`, read-only: set `GM_MASTER_MDB` or `master_mdb:` in
`config.yaml` if it isn't at `%USERPROFILE%\AppData\LocalLow\Cygames\Umamusume\master\master.mdb`.
Without it the parser falls back to formulas (tree, icons and levels are unaffected).

```powershell
py tools\replay.py captures                  # one line per turn: levels, tree, Wisdom, icons, best action
py tools\replay.py captures --no-master      # same, without master.mdb
py tools\make_fixture.py captures\<ns>R.msgpack tests\fixtures\<name>.json   # scrubbed test fixture
```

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

Everything subjective is in `config.yaml`: build targets, stat weights, energy price, fragment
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
  per race, `objective_race_next_turn`, `bursts_done`, `sp_bonus_on_board`.
- Using mods / packet capture may breach the game's terms of service. This tool is read-only.
