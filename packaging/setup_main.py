"""GM-Advisor-Setup.exe: installs the desktop app for the current user (gm/install.py).
packaging/build.ps1 bundles build/setup/app.zip and version.txt into it."""
import sys
import traceback
from pathlib import Path

from gm import gamesetup
from gm.install import DATA, NAME, install, launch, message


def main() -> None:
    here = Path(getattr(sys, "_MEIPASS", Path(__file__).parent))
    version = (here / "version.txt").read_text(encoding="utf-8").strip() if (here / "version.txt").exists() else "dev"
    try:
        exe = install(here / "app.zip", version, start=False)
    except Exception as e:      # noqa: BLE001
        log = DATA / "setup-error.log"
        try:
            log.parent.mkdir(parents=True, exist_ok=True)
            log.write_text(traceback.format_exc(), encoding="utf-8")
        except OSError:
            pass
        message(f"{NAME} could not be installed:\n\n{type(e).__name__}: {e}\n\n(details: {log})", 0x10)
        sys.exit(1)
    try:                                     # CarrotBlender in the game's Hachimi folder, if the user agrees
        cb = gamesetup.interactive(message, here / "thirdparty")
    except Exception as e:      # noqa: BLE001 – the app is installed either way
        cb = f"CarrotBlender: not set up ({type(e).__name__}: {e})."
    try:
        probe = gamesetup.setup_probe(message, here / "thirdparty")
    except Exception as e:
        probe = f"Rice Setup Probe could not be installed. {e}"
    launch(exe)
    message(f"{NAME} {version} is installed and starting.\n\n{cb}\n{probe}\n\n"
            "The advisor waits in the system tray until Umamusume opens. Ctrl+Shift+G shows or hides it.\n\n"
            "To turn automatic startup on or off, right-click the tray icon and select Start with Windows.")


if __name__ == "__main__":
    main()
