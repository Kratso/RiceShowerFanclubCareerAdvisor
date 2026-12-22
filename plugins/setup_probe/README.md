# Rice setup probe for Windows x64

These are developer notes. To install the released DLL, use [docs/RiceSetupProbe.md](../../docs/RiceSetupProbe.md).

For Race Watch, close the game and run UpdateRaceProbe.cmd to install the separate build from `build/probe-race`. Rebuild it after source changes with `plugins\setup_probe\build.cmd race`. The update uses the advisor installer’s backup and confirmation flow. Restart the advisor with the updated source and open **Races**. Leave **Follow game** checked. The live panel and overlay also embed this page and show it by themselves while a matched race plays. While the page requests the clock, the probe reads the active replay about every 80 ms. The advisor matches the winner’s raw finish time to one captured race and follows the game clock through pauses, speed changes and seeks. If no captured race matches the clock, the advisor searches horseACT files from the last 12 hours in `Documents\Saved races`. If the replay unloads, the Races page holds its last position. Skipping straight to results may unload the clock before a final sample arrives. Scrubbing or playing manually turns off tracking until you check **Follow game** or receive another batch.

During a career, the advisor also watches for the skill learning screen. Opening it brings purchase recommendations to the front, even in compact mode. Closing it restores the advisor. Purchases update after confirmation. With an older DLL or without the probe, use **Skills** and **Back to advisor** to switch manually.

The desktop advisor activates the installed DLL directly using the same local heartbeat as Viewer.cmd. No separate viewer is needed. The advisor reads setup snapshots while idle or planning, then uses the confirmed start from local captures during training. Live snapshots expire after three seconds. Closing both readers stops the heartbeat.

Use **Plan manually** to try another family with the last observed deck. **Follow game** resumes live updates. Open the in-game agenda to see missing shared G1s, hits and all targets. The calendar uses distinct trophies, so repeats only count once. Setup forecasts assume Grandmasters and use known cards. In-game priorities become available from the saved start request. Estimates are approximate and the history is local. Missing history uses priors. Missing or ambiguous lineups can leave forecasts incomplete.

This plugin uses Hachimi's startup library list. It does not need UmaLadder, screen recognition, the advisor server or a network connection. It is an experimental in-game mod. It can cause crashes or account penalties.

## Test

1. Close the game before installing or removing the DLL. Install.cmd is configured for the local Steam library on F. Use it only if the probe is not already installed. It preserves other plugins and saves a dated configuration backup.
2. Open Viewer.cmd and start the game normally through Steam. The DLL waits 15 seconds before checking Unity. The viewer should move from waiting to **Outside career setup**. A running independent career is outside setup.
3. Enter career setup and switch between two outfits. Confirm the trainee card ID changes.
4. Open a parent slot. Highlight a veteran, then cancel. Only **Preview only** should change. Confirm both parents, change one, then try a guest. Compare IDs, scores, slot order and ownership. Check two veterans of the same outfit.
5. On Support Formation, switch decks, edit one card, clear a slot and select a friend. Compare order and names. **Editing** means the game supplied its temporary deck record. **Saved** means the reader fell back to the stored deck. The game omits gaps from partial decks. Listed numbers describe list order until all five slots are filled. A preview in another dialog may not be committed to that record yet.
6. In Independent Training confirmation, open the agenda editor. The panel counts distinct scheduled G1 trophies against each accepted parent's wins, using the local advisor response captures and game master. Both counts the intersection. Repeating a race in another year does not earn another match. Missing means absent from this agenda, regardless of career goals or whether the trainee can enter. No races are changed. Major edits can update together if the game applies them as a batch.
7. Back out before spending TP. Verify the panel clears. Record which step, slot or field shows an error or fails to change. A visible time is the viewer clock. Snapshots older than three seconds are rejected.

Close the viewer to pause reads within five seconds. The plugin remains loaded until game exit. With the game closed, Remove.cmd removes only the probe entry and matching DLL. Configuration backups remain in the game's hachimi folder. If the game cannot start, run Remove.cmd before retrying.

## Diagnostics

The viewer touches %LOCALAPPDATA%\RiceSetupProbe\viewer.active. While active, the plugin samples about four times per second. It overwrites live.json in the same folder on changes and sends a heartbeat once per second. The last snapshot remains on disk. No lender names, account IDs, tokens, screenshots or process dumps are collected.

This is a runtime compatibility experiment. The game must expose the expected IL2CPP metadata and getter types. The native worker uses a managed runtime thread and never calls UI actions. Changes between reads can produce transient partial results. The advisor reads the snapshot locally while planning a career.

## Build and offline checks

Run plugins\setup_probe\build.cmd from the workspace with Visual Studio x64 C++ tools. Outputs are under build\setup_probe. Add `race` for the build that UpdateRaceProbe.cmd installs (build\probe-race) or `release` for the one packaging\build.ps1 ships (build\probe-release). All three use the same source. Run .venv\Scripts\python -m unittest plugins.setup_probe.test_probe to test simulated game objects, rendering data and configuration round trips. These tests do not establish live compatibility. Remove an older installed build before rebuilding because removal checks the DLL against the build output.
