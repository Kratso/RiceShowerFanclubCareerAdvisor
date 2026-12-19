"""Read-only Windows diagnostics for the live CarrotBlender feed."""
from pathlib import Path
import time


def game_pid():
    from gm.overlay import find_game, pid_of
    window = find_game()
    return pid_of(window) if window else None


def plugin(pid):
    """Return the running game's directory and whether it loaded the plugin."""
    import win32api
    import win32process
    from gm.gamesetup import DLL
    handle = win32api.OpenProcess(0x0410, False, pid)  # QUERY_INFORMATION | VM_READ
    try:
        game = Path(win32process.GetModuleFileNameEx(handle, 0)).parent
        loaded = any(Path(win32process.GetModuleFileNameEx(handle, module)).name.lower() == DLL.lower()
                     for module in win32process.EnumProcessModules(handle))
        return game, loaded
    finally:
        handle.Close()


def missing_message(game):
    from gm.gamesetup import status
    setup = status(game)
    if not setup.hachimi:
        return "Close the game. Install Hachimi Edge in the Steam game folder, then run Rice Shower Advisor - set up CarrotBlender from Start and reopen the game."
    if setup.ready:
        return ("The plugin is configured. Fully restart the game. If this persists, check that Hachimi Edge "
                "starts and that load_libraries in hachimi/config.json points to the installed CarrotBlender.dll.")
    reason = "CarrotBlender.dll is missing." if setup.dll == "missing" else "Hachimi isn't set to load the plugin."
    return reason + " Close the game, run Rice Shower Advisor - set up CarrotBlender from Start, then reopen the game."


class Connection:
    def __init__(self, source):
        self.source = source
        self.pid = None
        self.since = time.monotonic()
        self.observed = False

    def check(self):
        now = time.monotonic()
        try:
            pid = game_pid()
            if self.observed and pid != self.pid:
                self.since = now
            self.observed, self.pid = True, pid
            if not pid:
                return {"title": "Waiting for Umamusume", "detail": "Open the game and resume your career."}
            if self.source.last_response >= self.since:
                return {}
            if now - self.since < 10:
                return {}
            game, loaded = plugin(pid)
            if not loaded:
                return {"title": "CarrotBlender isn't loaded", "detail": missing_message(game)}
        except Exception:  # Includes pywintypes.error on access denied or game exit.
            return {"title": "Couldn't verify CarrotBlender",
                    "detail": "Run the game and advisor as the same Windows user with the same permissions."}
        return {"title": "CarrotBlender is loaded. Waiting for game data.",
                "detail": "Resume your career or advance a turn. If nothing changes, check that "
                          f"CarrotBlender/config.properties sends to 127.0.0.1 on UDP port {self.source.port}, "
                          "then restart the game."}
