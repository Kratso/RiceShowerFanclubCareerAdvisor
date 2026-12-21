# Rice Setup Probe for Windows x64

This optional Hachimi plugin reads career setup selections for Rice Shower Advisor. It runs inside the game. Mods may cause crashes or account penalties. The advisor can still plan manually without it.

## Install

1. Close Umamusume. Install Hachimi Edge separately if needed.
2. Download `RiceSetupProbe.dll` from the same release as your advisor. Open the Steam game folder containing `UmamusumePrettyDerby.exe`.
3. Back up `hachimi/config.json` and any existing `hachimi/RiceSetupProbe.dll`. Copy the downloaded DLL into the `hachimi` folder.
4. Add the JSON string `"hachimi\\RiceSetupProbe.dll"` once to the existing `load_libraries` array in `hachimi/config.json`. Preserve all other entries and settings. For example, a list with CarrotBlender could look like this.

```json
"load_libraries": [
  "CarrotBlender.dll",
  "hachimi\\RiceSetupProbe.dll"
]
```

5. Start the advisor and game normally. Allow 15 seconds after game startup. Change the trainee or a parent in career setup and check the advisor. Open the agenda to check shared G1s. CarrotBlender still supplies the career feed, veteran data and independent training history.

The advisor uses local files in `%LOCALAPPDATA%\RiceSetupProbe`. No separate viewer is required. To run the automatic setup later, open **Rice Shower Advisor - set up CarrotBlender** from the Start menu. The probe has its own prompt.

## Remove

Close the game. Remove only the probe entry from `load_libraries` and delete `hachimi/RiceSetupProbe.dll`. Removing the desktop app leaves game plugins in place.
