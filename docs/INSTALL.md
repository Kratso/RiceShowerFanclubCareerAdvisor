# Installing Rice Shower Advisor (Steam Global)

Rice Shower Advisor reads the game through **CarrotBlender**, a plugin for **Hachimi Edge** that sends
the game's server responses to `127.0.0.1:17229`, where Rice Shower Advisor listens. It never clicks
or changes anything in the game. The app used to be called GM Advisor. The installer's file name
and the data folder still use that name.

> **Risk.** Hachimi Edge and its plugins load into the game. Mods like this are against the
> game's terms of service and carry a small risk to your account. Rice Shower Advisor itself only reads.

## 1. Hachimi Edge (once)

Install Hachimi Edge with its Windows installer and point it at the game folder:
<https://hachimi.noccu.art/docs/hachimi/installing-windows>. **Don't install translations**:
on Global they can corrupt textures. If you already use Hachimi (for horseACT, for example),
skip this.

## 2. Rice Shower Advisor and CarrotBlender

The installer also asks separately about [Rice Setup Probe](RiceSetupProbe.md) for live
trainee, parent, deck and agenda detection, for showing skill purchases when you open the game's
skill screen, and for Race Watch to follow a race. Select No to do these by hand. The release
includes the standalone DLL and manual instructions.

1. Close the game.
2. Download `GM-Advisor-Setup.exe` from the release page and run it. It installs for your
   user only, with no admin rights needed.
3. The setup finds the game through Steam and offers to set up CarrotBlender. Say **Yes**. It:
   - copies `CarrotBlender.dll` (v0.3.0, from [qwcan/CarrotBlender](https://github.com/qwcan/CarrotBlender),
     MIT) next to `UmamusumePrettyDerby.exe`, unless you already have one there;
   - adds `"CarrotBlender.dll"` to `load_libraries` in `hachimi\config.json`, keeping every
     plugin already listed (horseACT, ...), after saving a backup as
     `hachimi\config.json.gm-advisor.bak`.
4. Start Umamusume. The advisor waits in the Windows system tray after setup and opens
   over the game automatically. When the game closes, it returns to the tray.

**Start with Windows** is on by default for your Windows account. To opt out, right-click
the Rice Shower Advisor icon near the clock (check the hidden icons under **^**) and
uncheck **Start with Windows**. Updates keep your choice. You can still open the advisor
from the Start menu or desktop shortcut.

Click **×** to hide the advisor in the tray. Click the tray icon or press **Ctrl+Shift+G**
to bring it back, even before starting the game.
Choose **Quit** from the tray menu to stop it for this session.

If you said No, or installed Hachimi later, run **Rice Shower Advisor - set up CarrotBlender** from the
Start menu at any time. It offers both plugins. If the game isn't found through Steam, set it up by hand (below).

## 3. What it should look like

Your game folder (Steam: right-click the game → Manage → Browse local files):

### Hachimi Edge + CarrotBlender

```text
UmamusumePrettyDerby\
├─ UmamusumePrettyDerby.exe
├─ CarrotBlender.dll              ← the plugin
├─ CarrotBlender\
│  └─ config.properties           ← made by CarrotBlender on its first run; leave it as is
└─ hachimi\
   └─ config.json                 ← Hachimi's settings
```

In `hachimi\config.json`, among Hachimi's other settings:

```json
"load_libraries": [
  "CarrotBlender.dll"
]
```

### Hachimi Edge + CarrotBlender + horseACT

```text
UmamusumePrettyDerby\
├─ UmamusumePrettyDerby.exe
├─ CarrotBlender.dll
├─ horseACT.dll
├─ CarrotBlender\
│  └─ config.properties
└─ hachimi\
   ├─ config.json
   └─ horseACTConfig.json         ← horseACT's own settings (keep your key private)
```

```json
"load_libraries": [
  "horseACT.dll",
  "CarrotBlender.dll"
]
```

The plugins don't interfere with each other. The order doesn't matter, and any other plugin
you use (uma_it_plugin.dll, for example) stays in the list too.

If you installed Rice Setup Probe, `hachimi\RiceSetupProbe.dll` is also there, and the list has
`"hachimi\\RiceSetupProbe.dll"`.

### By hand

1. Close the game.
2. Put `CarrotBlender.dll` (attached to the release, or from
   [qwcan/CarrotBlender releases](https://github.com/qwcan/CarrotBlender/releases)) in the game folder.
3. Add `"CarrotBlender.dll"` to `load_libraries` in `hachimi\config.json`, as above. Entries
   are relative to the game folder, not to `hachimi\`. A DLL kept in `hachimi\` needs
   `"hachimi\\CarrotBlender.dll"`. With horseACT and uma_it_plugin also installed, it looks
   like this:

   ![load_libraries with horseACT, uma_it_plugin and CarrotBlender](images/hachimi-load-libraries.png)
4. Leave `CarrotBlender\config.properties` at its defaults (127.0.0.1, port 17229).

## 4. Check it works

- During a career, the panel shows the current turn and changes with each screen.
- On Windows the live panel checks the running game after a short startup delay.
  If **CarrotBlender isn't loaded**, close the game and run **Rice Shower Advisor - set up CarrotBlender**
  from Start. An empty `"load_libraries": []` in `hachimi\config.json` leaves the plugin disabled.
  If setup already looks correct, restart the game and check that Hachimi Edge loads the listed DLL.
  If the plugin is loaded but the panel is waiting for data, resume your career or advance a turn.
  The notice clears automatically once a live game response arrives.
- Is CarrotBlender loaded? While the game runs, this prints a path ending in `CarrotBlender.dll`:

  ```powershell
  (Get-Process UmamusumePrettyDerby).Modules | Where-Object ModuleName -match carrot | Select-Object FileName
  ```

- **"Rice Shower Advisor can't listen for the game"**: another program holds UDP 17229, usually
  UmaLauncher or a second advisor panel. Close it, or set UmaLauncher's CarrotBlender port to another one (e.g. 17230).
- Nothing arrives: check the `load_libraries` entry, and restart the game after any change.

## Automatic reports

Task Manager can show a second **Rice Shower Advisor** process. At startup and between
careers it checks for missing or damaged reports. After a career the app also refreshes
the event database. These jobs run one at a time and exit when finished. They read saved
captures in small batches, so a large history can take a few minutes to scan.

Tester versions send the reports of your finished careers, including earlier ones, to the
advisor's developer: the advisor's picks, your picks and the final result, with a random install
id, the app version and your name if you typed one. Captures and account data are not sent.
Turn it off on the end-of-career screen or the Reports page. Nothing is sent before one of them
has shown you the notice.

After the receiver confirms an upload, the desktop app automatically removes that
career’s raw turn captures from its own capture folder. This includes earlier uploads.
The app first saves event statistics and checks the readable reports and decision log.
It keeps those files, Past results, shared data such as race replays, and anything it
cannot confidently match to the career. Cleanup waits while the career or its finish
screen is active. Failed or pending uploads keep their captures.

You can still read and export a cleaned career, but you can no longer replay all its
turns or rescore it. To keep raw captures, set `cleanup_sent: false` under `reports`
in `%LOCALAPPDATA%\GM Advisor\config.yaml` before starting the app. Turning off
automatic reports also stops cleanup.

## Updating and removing

- New versions show a notice in the panel. **Update now** installs them between careers. If the
  new version has a newer Rice Setup Probe, close the game and accept its update when asked.
- Uninstall Rice Shower Advisor from Settings > Apps. Your captures and reports stay in
  `%LOCALAPPDATA%\GM Advisor`.
- To remove CarrotBlender: close the game, take `"CarrotBlender.dll"` out of `load_libraries`
  (or restore `config.json.gm-advisor.bak`), and delete the DLL.
- To remove Rice Setup Probe, follow [its guide](RiceSetupProbe.md#remove).
