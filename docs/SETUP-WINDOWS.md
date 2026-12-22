# Setup on Windows (Steam Global client)

This page is for running the advisor from a source checkout. To install the app, use
[INSTALL.md](INSTALL.md): it needs no Python and can set up CarrotBlender for you.

Three parts: the advisor itself (Python), one in-game DLL that exposes the game's
decrypted server responses, and a one-off probe that shows how that DLL delivers them.
UmaLauncher is **not** needed; the advisor takes its place on the companion-feed port.

> **Risk.** Both in-game options load a DLL into the game. Trackside's own README states that
> this is against the game's Terms of Service and carries "a small but real risk of an account
> ban". The advisor only reads data and never clicks, but the DLL is the risky part. Your call.

## 1. The advisor (Python)

1. Install Python 3.12 if `py --version` doesn't print 3.12 or newer:
   ```powershell
   winget install Python.Python.3.12
   ```
2. Create the virtual environment and install dependencies:
   ```powershell
   cd D:\Documents\WS\umaapp
   py -m venv .venv
   .venv\Scripts\activate
   pip install -r requirements.txt
   ```
3. Check it works. The tests should pass, and the panel should open at http://127.0.0.1:8765:
   ```powershell
   py -m unittest
   py -m gm.serve --source json examples\turn_classic_june.json
   ```
   Stop the panel with Ctrl+C.

Every later command assumes a PowerShell window in `D:\Documents\WS\umaapp` with
`.venv\Scripts\activate` already run.

## 2. Find the game folder

In Steam: right-click **Umamusume: Pretty Derby** → **Manage** → **Browse local files**. The folder
that opens contains `UmamusumePrettyDerby.exe`; it's called `<game>` below. Copy its path. The
probe and option A need it.

## 3. Install ONE in-game data source

**Option A (Hachimi Edge + CarrotBlender) is what the advisor decodes:** UDP to 127.0.0.1:17229,
read by the `carrotblender` source. Option B (Trackside) should also work, but its feed format isn't
confirmed yet. Run the probe to check.

### Option B: Trackside

Source: <https://github.com/TheCing/Trackside>

1. Close the game.
2. From the repository's **Releases**, download `Trackside.zip`. If you also run Hachimi, use
   `Trackside+Hachimi.zip` instead.
3. Extract **all three** files from the zip into `<game>`, next to `UmamusumePrettyDerby.exe`.
   These are `version.dll` (the loader), `trackside_version.dll` and `trackside.dll`.
4. Set the game to Windowed or Borderless in its settings. Trackside draws inside the game window.
5. Start the game. Press **Insert** to open the Trackside menu. Look for **Companion feed
   (CarrotBlender)**. If it has an on/off toggle, turn it on. This is the feed on port 17229 that
   the advisor reads.
6. Antivirus may flag `version.dll`. Trackside documents this as a false positive; allow it
   only if you're comfortable with that.

Uninstall: close the game and delete those three files.

### Option A: Hachimi Edge + CarrotBlender

Sources: <https://hachimi.noccu.art/docs/hachimi/installing-windows>,
<https://github.com/qwcan/CarrotBlender>

1. Install Hachimi Edge with its Windows installer, and point it at `<game>`. Hachimi's docs
   list the Steam Global client as supported. **Don't install translations**: on Global they can
   corrupt textures.
2. Download `CarrotBlender.dll` from the
   [qwcan/CarrotBlender releases](https://github.com/qwcan/CarrotBlender/releases). The advisor's
   own releases carry the same file.
3. Put it in `<game>` itself, next to `UmamusumePrettyDerby.exe`. Then add its name to
   `load_libraries` in `<game>\hachimi\config.json`, keeping any entries already there:
   ```json
   "load_libraries": ["CarrotBlender.dll"]
   ```
   Paths in `load_libraries` are relative to `<game>`, **not** to the `hachimi` folder. If you keep
   the DLL in `<game>\hachimi\`, the entry must be `"hachimi\\CarrotBlender.dll"`.
4. Start the game. On first run CarrotBlender creates `<game>\CarrotBlender\config.properties`
   (host 127.0.0.1, port 17229, 30000-byte chunks). The defaults are right; leave the file alone.
5. Check it loaded: while the game runs, this should print a path ending in `CarrotBlender.dll`:
   ```powershell
   (Get-Process UmamusumePrettyDerby).Modules | Where-Object ModuleName -match carrot | Select-Object FileName
   ```

How it sends data: **UDP** datagrams to 127.0.0.1:17229. Each message is AES-CBC encrypted and
split into chunks, and a 4-byte prefix comes before the msgpack body. `capture/carrotblender.py`
decodes them.

Uninstall: run the Hachimi installer again and choose uninstall.

Optional: [Rice Setup Probe](RiceSetupProbe.md) adds live career setup, skill screen detection and
Race Watch sync. Build it from source with `plugins\setup_probe\build.cmd` (see its
[developer notes](../plugins/setup_probe/README.md)).

### Already using UmaLauncher-Global?

UmaLauncher-Global only shows career data if one of the two options above is already feeding it,
so a working UmaLauncher means the in-game half is done. Check it during a career turn: if its
helper table updates (stats, and GM fragments if shown), packets are flowing.

UmaLauncher itself receives CarrotBlender's UDP on 127.0.0.1:17229 (its "Could not bind to
127.0.0.1:17229" error means another instance has the port). The advisor needs that port, so either:

- **Close UmaLauncher** while using the probe or the advisor (simplest), or
- **Run both:** in UmaLauncher's settings change **CarrotBlender Port** to another port, e.g.
  17230, and let the advisor sit on 17229 and pass every datagram on:
  `py -m gm.serve --source carrotblender --save captures --forward-udp 17230`.

## 4. Run the probe (once)

The probe listens on UDP and TCP on 17229 and 4693, saves every raw datagram, and decodes
CarrotBlender messages. It confirms real packets decode before you rely on the advisor. For
Trackside, it also works out which side of port 17229 listens and what format the feed sends.

1. **Close UmaLauncher** if it's running, or it will hold the port.
2. **Start the game first** and wait for the title or home screen. If the feed is a server, it
   has to claim port 17229 before the probe does.
3. Start the probe. Pass the game folder so it also checks for dumped `*.msgpack` files:
   ```powershell
   py tools\probe.py --game-dir "<game>"
   ```
4. In the game, enter or continue a Grand Masters career and **click through one training
   turn** (ideally two).
5. Press Ctrl+C in the probe window. It prints a summary and writes everything to
   `captures\probe-<date>-<time>\`, including `summary.txt`, `log.txt`, the raw `*.msgpack` files
   and decoded `*.json`.
6. Send `summary.txt` and `log.txt`. The `=>` line at the bottom says what to do next:
   - "CarrotBlender UDP on port 17229 decodes": use
     `py -m gm.serve --source carrotblender --save captures`
   - "UDP datagrams arrived but none decoded": also send the `udp-17229` folder (raw datagrams)
   - "The DLL POSTs to 127.0.0.1:17229/…": the existing relay works as is:
     `py -m gm.serve --source relay --save captures`
   - "The DLL dumps files": use `py -m gm.serve --source dump <that folder>`
   - Anything else (push stream, websocket): a matching source gets added. The log has
     what's needed.

## 5. Phase 0 captures

Once the probe has shown that data arrives, play a few turns of a GM run with saving on, e.g.
`py -m gm.serve --source carrotblender --save captures`. Try to include a turn with an ×2 icon, a
crystal forming, a full tree, absorbing a Wisdom, and a race. Then follow the README's Phase 0
checklist (`tools\dump_keys.py`) and copy a handful of `*R.msgpack` files into `tests\fixtures\`.

## Troubleshooting

| Symptom | Fix |
|---|---|
| Is CarrotBlender loaded at all? | Run the module check in option A, step 5. No output means a wrong `load_libraries` path, or the game wasn't restarted. |
| Probe: "Nothing arrived", Hachimi setup | `load_libraries` paths are relative to `<game>`, not to `<game>\hachimi`. A DLL in `<game>\hachimi\` needs `"hachimi\\CarrotBlender.dll"`, a bare `"CarrotBlender.dll"` only works if the file is in `<game>` itself. Restart the game after fixing. |
| Probe: "Nothing arrived" | Is the DLL loaded? For Trackside, does Insert open its menu? Was UmaLauncher closed? Did you click through a turn, not just the menus? |
| Probe log warns that UmaLauncher owns the port | Close UmaLauncher and run the probe again |
| Probe says LISTEN on 17229 but the game was already running | The feed is probably a client that POSTs, and LISTEN is the correct mode. Play a turn. |
| Probe started before the game, nothing arrives | Stop it, start the game first, then run the probe again |
| `Could not bind to 127.0.0.1:17229` (UmaLauncher or relay) | Another program holds the port; close the other one |
| Antivirus quarantines `version.dll` | See option B, step 6 |
| Textures broken after Hachimi | Remove the translations; reinstall Hachimi without them |
