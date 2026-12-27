"""An opt-in Windows alert for the current Independent Training countdown."""
import logging
from pathlib import Path
import sys
import threading
import time

from .sparks import read_json, write_json
from .version import APP_NAME

LOG = logging.getLogger(__name__)


def _balloon(name):
    """Own a short-lived notification icon on this thread. Never focus the game."""
    import win32api
    import win32con
    import win32gui as gui

    icon = Path(__file__).resolve().parents[1] / "packaging" / "gm_advisor.ico"
    hwnd = gui.CreateWindow("STATIC", APP_NAME, 0, 0, 0, 0, 0, 0, 0, win32api.GetModuleHandle(None), None)
    handle = None
    try:
        if icon.is_file():
            handle = gui.LoadImage(0, str(icon), win32con.IMAGE_ICON, 0, 0,
                                   win32con.LR_LOADFROMFILE | win32con.LR_DEFAULTSIZE)
        image = handle or gui.LoadIcon(0, win32con.IDI_APPLICATION)
        gui.Shell_NotifyIcon(gui.NIM_ADD, (hwnd, 1, gui.NIF_ICON | gui.NIF_TIP, 0, image, APP_NAME))
        try:
            message = f"{name[:90]} finished Independent Training. Collect the results in game."
            gui.Shell_NotifyIcon(gui.NIM_MODIFY, (hwnd, 1, gui.NIF_INFO, 0, 0, "", message,
                                                 10000, APP_NAME, gui.NIIF_INFO))
            # Removing the icon immediately can cancel the notification.
            until = time.monotonic() + 12
            while time.monotonic() < until and not gui.PumpWaitingMessages():
                time.sleep(.1)
        finally:
            gui.Shell_NotifyIcon(gui.NIM_DELETE, (hwnd, 1))
    finally:
        gui.DestroyWindow(hwnd)
        if handle:
            gui.DestroyIcon(handle)


def notify(name):
    def show():
        try:
            _balloon(name)
        except Exception:
            LOG.exception("Windows training notification failed")

    threading.Thread(target=show, name="training-notification", daemon=True).start()


class TrainingAlerts:
    """One timer per live feed, shared across every tab. Ignore already-ended replays."""
    def __init__(self, path, source, send=notify):
        self.path = path
        self.available = sys.platform == "win32" and source in ("carrotblender", "relay", "dump")
        self.send = send
        data = read_json(path, {})
        self.enabled = isinstance(data, dict) and data.get("enabled") is True
        self.last = data.get("last") if isinstance(data, dict) else None
        self.armed = None

    def configure(self, enabled):
        write_json(self.path, {"enabled": enabled, "last": self.last})
        self.enabled = enabled
        if not enabled:
            self.armed = None

    def check(self, training, now):
        if not (self.available and self.enabled and training):
            self.armed = None
            return
        key = f"{training['card']}/{int(training['start'])}"
        if now < training["end"]:
            self.armed = key
            return
        armed = self.armed
        self.armed = None
        if armed != key or self.last == key:
            return
        self.last = key
        try:
            write_json(self.path, {"enabled": True, "last": key})
        except OSError:
            LOG.exception("Could not save the last training notification")
        try:
            self.send(training["name"])
        except Exception:
            LOG.exception("Could not start training notification")
