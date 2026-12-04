"""GM-Advisor-Setup.exe: installs the desktop app for the current user (gm/install.py).
packaging/build.ps1 bundles build/setup/app.zip and version.txt into it."""
import sys
import traceback
from pathlib import Path

from gm.install import DATA, NAME, install, message


def main() -> None:
    here = Path(getattr(sys, "_MEIPASS", Path(__file__).parent))
    version = (here / "version.txt").read_text(encoding="utf-8").strip() if (here / "version.txt").exists() else "dev"
    try:
        install(here / "app.zip", version)
    except Exception as e:      # noqa: BLE001
        log = DATA / "setup-error.log"
        try:
            log.parent.mkdir(parents=True, exist_ok=True)
            log.write_text(traceback.format_exc(), encoding="utf-8")
        except OSError:
            pass
        message(f"{NAME} could not be installed:\n\n{type(e).__name__}: {e}\n\n(details: {log})", 0x10)
        sys.exit(1)
    message(f"{NAME} {version} is installed and starting.\n\nIt opens on top of the game. Ctrl+Shift+G hides "
            "and shows it. Start it again from the Start menu or the desktop shortcut.")


if __name__ == "__main__":
    main()
