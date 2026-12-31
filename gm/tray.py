"""Windows notification icon. Its message loop also runs before WebView2 starts."""
from pathlib import Path
import sys
import threading

import win32api
import win32con as C
import win32gui as gui

from gm import install
from gm.version import APP_NAME

CALLBACK = C.WM_APP + 1
SHOW, HIDE, STARTUP, QUIT = range(1, 5)


class Tray:
    def __init__(self, overlay):
        self.overlay = overlay
        self.installed = Path(sys.executable) == install.DEST / install.EXE
        self.hwnd = None
        self.ready = threading.Event()
        self.thread = threading.Thread(target=self._run, name="tray", daemon=True)

    def start(self):
        self.thread.start()
        self.ready.wait()

    def close(self):
        if self.hwnd:
            gui.PostMessage(self.hwnd, C.WM_CLOSE, 0, 0)
            self.thread.join(timeout=2)

    def _add_icon(self, *_):
        flags = gui.NIF_ICON | gui.NIF_MESSAGE | gui.NIF_TIP
        gui.Shell_NotifyIcon(gui.NIM_ADD, (self.hwnd, 1, flags, CALLBACK, self.icon, APP_NAME))
        return 0

    def _run(self):
        atom = None
        self.icon = None
        try:
            wc = gui.WNDCLASS()
            wc.hInstance = win32api.GetModuleHandle(None)
            wc.lpszClassName = "RiceShowerAdvisorTray"
            wc.lpfnWndProc = {CALLBACK: self._click, C.WM_COMMAND: self._command,
                              C.WM_CLOSE: self._close, gui.RegisterWindowMessage("TaskbarCreated"): self._add_icon}
            atom = gui.RegisterClass(wc)
            self.hwnd = gui.CreateWindow(atom, APP_NAME, 0, 0, 0, 0, 0, 0, 0, wc.hInstance, None)
            path = Path(__file__).resolve().parents[1] / "packaging" / "gm_advisor.ico"
            self.icon = gui.LoadImage(0, str(path), C.IMAGE_ICON, 0, 0, C.LR_LOADFROMFILE | C.LR_DEFAULTSIZE)
            try:
                self._add_icon()
            except gui.error as e:
                # Explorer may not be ready yet at sign-in. TaskbarCreated retries.
                print(f"Waiting for the taskbar: {e}")
            self.ready.set()
            gui.PumpMessages()
        except Exception as e:
            print(f"Tray unavailable: {e}")
        finally:
            self.ready.set()
            if self.hwnd:
                try:
                    gui.Shell_NotifyIcon(gui.NIM_DELETE, (self.hwnd, 1))
                except gui.error:
                    pass  # Explorer may already have exited.
                gui.DestroyWindow(self.hwnd)
                self.hwnd = None
            if self.icon:
                gui.DestroyIcon(self.icon)
            if atom:
                gui.UnregisterClass(wc.lpszClassName, wc.hInstance)

    def _close(self, *_):
        gui.PostQuitMessage(0)
        return 0

    def _click(self, hwnd, msg, wparam, event):
        if event == C.WM_LBUTTONUP:
            self.overlay.toggle(show=True, focus=True)
        elif event == C.WM_RBUTTONUP:
            menu = gui.CreatePopupMenu()
            try:
                gui.AppendMenu(menu, C.MF_STRING, SHOW, "Show advisor")
                if self.overlay.shown:
                    gui.AppendMenu(menu, C.MF_STRING, HIDE, "Hide advisor")
                if self.installed:
                    try:
                        checked = C.MF_CHECKED if install.startup_enabled() else 0
                    except OSError:
                        checked = C.MF_GRAYED
                    gui.AppendMenu(menu, C.MF_STRING | checked, STARTUP, "Start with Windows")
                gui.AppendMenu(menu, C.MF_SEPARATOR, 0, "")
                gui.AppendMenu(menu, C.MF_STRING, QUIT, "Quit")
                x, y = gui.GetCursorPos()
                try:
                    gui.SetForegroundWindow(hwnd)
                except gui.error:
                    pass  # Windows can refuse a foreground change.
                gui.TrackPopupMenu(menu, C.TPM_RIGHTBUTTON, x, y, 0, hwnd, None)
                gui.PostMessage(hwnd, C.WM_NULL, 0, 0)
            finally:
                gui.DestroyMenu(menu)
        return 0

    def _command(self, hwnd, msg, command, lparam):
        if command == SHOW:
            self.overlay.toggle(show=True, focus=True)
        elif command == HIDE:
            self.overlay.toggle(show=False)
        elif command == STARTUP and self.installed:
            try:
                install.set_startup(not install.startup_enabled())
            except OSError as e:
                install.message(f"Could not change Start with Windows.\n\n{e}", 0x10)
        elif command == QUIT:
            self.overlay.quit()
        return 0
