"""Set up CarrotBlender, the Hachimi Edge plugin that sends the game's responses to Rice Shower Advisor
(UDP 127.0.0.1:17229).

    "Rice Shower Advisor.exe" --setup-game          # Start menu: "Rice Shower Advisor - set up CarrotBlender"
    GM-Advisor-Setup.exe                   # offers it right after installing the app

What it does, only after the user says yes:

* finds the game folder through Steam (app 3224770; every Steam library);
* checks Hachimi Edge is installed there (`<game>\\hachimi\\config.json`). Hachimi itself is
  never installed by us: it has its own installer;
* copies the bundled CarrotBlender.dll next to UmamusumePrettyDerby.exe when there is none
  (an existing one, any version, is kept);
* adds "CarrotBlender.dll" to Hachimi's `load_libraries`, keeping every other entry (horseACT,
  uma_it_plugin, ...), after a backup of config.json (config.json.gm-advisor.bak).

The game must be closed: Windows locks a loaded DLL, and Hachimi reads its config at start.
CarrotBlender's own config (`<game>\\CarrotBlender\\config.properties`, made on its first run)
defaults to 127.0.0.1:17229, which is what Rice Shower Advisor listens on.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path

APP_ID = "3224770"                      # Umamusume: Pretty Derby (Steam, Global)
GAME_EXE = "UmamusumePrettyDerby.exe"
DLL = "CarrotBlender.dll"
LICENSE = "CarrotBlender-LICENSE.txt"
# The CarrotBlender build shipped in the installer (packaging/build.ps1 downloads and checks it).
CB_VERSION = "0.3.0"
CB_URL = f"https://github.com/qwcan/CarrotBlender/releases/download/v{CB_VERSION}/{DLL}"
CB_SHA256 = "40f2dfe099b64e1936d5fd244f101828da807d175c0c30679e3e5b8d902fc189"

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def bundled() -> Path:
    """Folder with the shipped CarrotBlender.dll and its license (build\\thirdparty in a checkout)."""
    base = getattr(sys, "_MEIPASS", None)
    return Path(base) / "thirdparty" if base else Path(__file__).resolve().parent.parent / "build" / "thirdparty"


def sha256(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


# ---------------------------------------------------------------- finding the game

def steam_roots() -> list[Path]:
    roots = []
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam") as k:
            roots.append(Path(winreg.QueryValueEx(k, "SteamPath")[0]))
    except OSError:
        pass
    roots.append(Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")) / "Steam")
    return list(dict.fromkeys(r.resolve() for r in roots if r.exists()))


def libraries(steam: Path) -> list[Path]:
    libs = [steam]
    vdf = steam / "steamapps" / "libraryfolders.vdf"
    try:
        for m in re.finditer(r'"path"\s+"([^"]+)"', vdf.read_text(encoding="utf-8", errors="replace")):
            libs.append(Path(m.group(1).replace("\\\\", "\\")))
    except OSError:
        pass
    return list(dict.fromkeys(libs))


def find_game() -> Path | None:
    """The game folder (with UmamusumePrettyDerby.exe), from Steam's libraries."""
    for steam in steam_roots():
        for lib in libraries(steam):
            apps = lib / "steamapps"
            manifest = apps / f"appmanifest_{APP_ID}.acf"
            if manifest.is_file():
                m = re.search(r'"installdir"\s+"([^"]+)"', manifest.read_text(encoding="utf-8", errors="replace"))
                if m and (apps / "common" / m.group(1) / GAME_EXE).is_file():
                    return apps / "common" / m.group(1)
            for exe in (apps / "common").glob(f"*/{GAME_EXE}"):
                return exe.parent
    return None


def game_running() -> bool:
    try:
        out = subprocess.run(["tasklist", "/FI", f"IMAGENAME eq {GAME_EXE}", "/NH"], capture_output=True,
                             text=True, creationflags=NO_WINDOW).stdout
    except OSError:
        return False
    return GAME_EXE.lower() in out.lower()


# ---------------------------------------------------------------- state and changes

def _listed(entries: list, name: str = DLL) -> bool:
    return any(isinstance(e, str) and Path(e.replace("\\", "/")).name.lower() == name.lower() for e in entries)


@dataclass
class Status:
    game: Path
    hachimi: bool = False               # <game>\hachimi\config.json exists
    dll: str = "missing"                # "missing" | "shipped" (= the bundled build) | "other" (kept)
    listed: bool = False                # in load_libraries
    plugins: list = field(default_factory=list)    # load_libraries as it is

    @property
    def ready(self) -> bool:
        return self.hachimi and self.dll != "missing" and self.listed

    def changes(self, src: Path | None = None) -> list[str]:
        out = []
        if self.dll == "missing":
            out.append(f"copy {DLL} {CB_VERSION} next to {GAME_EXE}")
        if not self.listed:
            keep = ", ".join(self.plugins) if self.plugins else "none yet"
            out.append(f"add {DLL} to Hachimi's load_libraries (keeping: {keep})")
        return out


def status(game: Path) -> Status:
    st = Status(game)
    cfg = game / "hachimi" / "config.json"
    st.hachimi = cfg.is_file()
    dll = game / DLL
    if dll.is_file():
        st.dll = "shipped" if sha256(dll) == CB_SHA256 else "other"
    if st.hachimi:
        try:
            libs = json.loads(cfg.read_text(encoding="utf-8")).get("load_libraries") or []
        except (OSError, ValueError):
            libs = []
        st.plugins = [e for e in libs if isinstance(e, str)]
        st.listed = _listed(st.plugins)
        # a DLL kept in the hachimi folder and listed as "hachimi\\CarrotBlender.dll" also counts
        if st.dll == "missing" and st.listed and any((game / e).is_file() for e in st.plugins if _listed([e])):
            st.dll = "other"
    return st


def apply(game: Path, src: Path | None = None) -> list[str]:
    """Make the changes `status(game).changes()` lists. Returns what was done."""
    st = status(game)
    if not st.hachimi:
        raise RuntimeError("Hachimi Edge is not installed in this game folder")
    done = []
    if st.dll == "missing":
        src = src or bundled()
        dll = src / DLL
        if not dll.is_file() or sha256(dll) != CB_SHA256:
            raise RuntimeError(f"the bundled {DLL} is missing or damaged")
        shutil.copy2(dll, game / DLL)
        if (src / LICENSE).is_file():
            shutil.copy2(src / LICENSE, game / LICENSE)
        done.append(f"copied {DLL} {CB_VERSION}")
    if not st.listed:
        cfg = game / "hachimi" / "config.json"
        text = cfg.read_text(encoding="utf-8")
        data = json.loads(text)
        libs = [e for e in (data.get("load_libraries") or []) if isinstance(e, str)]
        data["load_libraries"] = libs + [DLL]
        shutil.copy2(cfg, cfg.with_name("config.json.gm-advisor.bak"))
        tmp = cfg.with_name("config.json.gm-advisor.tmp")
        tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, cfg)
        done.append(f"added {DLL} to load_libraries (backup: config.json.gm-advisor.bak)")
    return done


# ---------------------------------------------------------------- the dialogs (setup and --setup-game)

RISK = ("CarrotBlender is a Hachimi plugin: it loads into the game. Mods like this are against the "
        "game's terms of service and carry a small risk to your account. Rice Shower Advisor itself only reads.")
HACHIMI = "https://hachimi.noccu.art/docs/hachimi/installing-windows"


def interactive(message, src: Path | None = None, quiet_if_ready: bool = True) -> str:
    """Ask and set up, with Windows message boxes (`message(text, flags) -> int`, gm.install).
    Returns one line for the setup's final message."""
    game = find_game()
    if game is None:
        message("Rice Shower Advisor could not find the game through Steam.\n\nSet up CarrotBlender by hand: "
                "see the install steps on the release page.", 0x30)
        return "CarrotBlender: game not found, set it up by hand (release page)."
    st = status(game)
    if not st.hachimi:
        message(f"Hachimi Edge is not installed in\n{game}\n\nRice Shower Advisor reads the game through CarrotBlender, "
                f"a Hachimi plugin. Install Hachimi Edge first ({HACHIMI}; no translations on Global), then "
                "run \"Rice Shower Advisor - set up CarrotBlender\" from the Start menu.", 0x30)
        return "CarrotBlender: install Hachimi Edge first, then run \"set up CarrotBlender\"."
    if st.ready:
        if not quiet_if_ready:
            message(f"CarrotBlender is already set up in\n{game}\n\nPlugins loaded by Hachimi: "
                    + ", ".join(st.plugins), 0x40)
        return "CarrotBlender: already set up."
    steps = "\n".join(f"• {c}" for c in st.changes())
    if message(f"Set up CarrotBlender so Rice Shower Advisor can read the game?\n\nGame folder:\n{game}\n\n{steps}\n\n"
               f"A backup of Hachimi's config.json is kept. {RISK}", 0x24) != 6:          # Yes / No
        return "CarrotBlender: not set up (run \"Rice Shower Advisor - set up CarrotBlender\" any time)."
    while game_running():
        if message("Close the game first: Hachimi reads its plugin list when the game starts.", 0x35) != 4:   # Retry
            return "CarrotBlender: not set up, the game was running."
    try:
        done = apply(game, src)
    except Exception as e:      # noqa: BLE001
        message(f"CarrotBlender could not be set up:\n\n{type(e).__name__}: {e}", 0x10)
        return "CarrotBlender: setup failed."
    if not quiet_if_ready:
        message("CarrotBlender is set up:\n\n" + "\n".join(f"• {d}" for d in done)
                + "\n\nStart the game: Rice Shower Advisor picks up the next career screen.", 0x40)
    return "CarrotBlender: set up (" + "; ".join(done) + ")."


def setup_probe(message, src=None, quiet_if_ready=True):
    """Offer the optional reader independently, including on CarrotBlender upgrades."""
    from plugins.setup_probe.install import DLL as reader, ENTRY, change

    game = find_game()
    if not game or not (game / "hachimi" / "config.json").is_file():
        return "Rice Setup Probe skipped. Install Hachimi Edge first."
    source = (src or bundled()) / reader
    dest = game / "hachimi" / reader
    try:
        config = json.loads((dest.parent / "config.json").read_text(encoding="utf-8-sig"))
        libraries = config.get("load_libraries", [])
        if not isinstance(libraries, list) or not all(isinstance(s, str) for s in libraries):
            raise ValueError("Invalid load_libraries in Hachimi config.json")
        entries = [s for s in libraries if _listed([s], reader)]
        if entries and (len(entries) != 1 or entries[0].replace("/", "\\").casefold() != ENTRY.casefold()):
            raise ValueError("A custom RiceSetupProbe.dll entry exists. Check its location before installing manually.")
        upgrade = dest.exists() and sha256(dest) != sha256(source)
        if upgrade and not entries:
            raise ValueError("An unregistered RiceSetupProbe.dll already exists. Check it before installing manually.")
        if entries and dest.is_file() and not upgrade:
            if not quiet_if_ready:
                message("Rice Setup Probe is already installed.", 0x40)
            return "Rice Setup Probe is already installed."
        action = "Update" if upgrade else "Install"
        changes = ("The existing DLL will be backed up and replaced." if upgrade else
                   "Setup will add the DLL to Hachimi’s startup list if needed and back up the config before editing it.")
        if message(f"{action} the optional Rice Setup Probe for career setup and Race Watch?\n\n"
                   "It reads the trainee, parents, support cards, agenda and replay clock and writes a local snapshot "
                   "for the advisor. You can still plan manually if you skip this.\n\n"
                   f"{dest}\n\n{changes}\n\nGame mods can cause crashes or account penalties.", 0x134) != 6:
            return "Rice Setup Probe skipped. Manual planning remains available."
        while game_running():
            if message("Close Umamusume before installing Rice Setup Probe. Retry when the game is closed.", 0x35) != 4:
                return "Rice Setup Probe skipped while the game was running."
        change(game, source, upgrade=upgrade)
    except (OSError, ValueError, RuntimeError, AttributeError) as exc:
        message(f"Rice Setup Probe could not be installed.\n\n{exc}", 0x10)
        return "Rice Setup Probe setup failed."
    if not quiet_if_ready:
        message("Rice Setup Probe is ready. Start the game normally.", 0x40)
    return "Rice Setup Probe is ready."
